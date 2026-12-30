"""拾影·集流 —— 常驻 Python 内核。

由 server.cjs 启动时拉起一个长期存活的进程，通过 stdin/stdout 的 JSON 行通信，
避免每次请求都新建 Python 子进程（在受限宿主环境下子进程创建会偶发失败）。
"""
from __future__ import annotations

import json
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import guanliu as g

# guanliu 与 studio 存在同名动作时，以 studio 的新实现为准
STUDIO_PRIORITY = {"clear_history"}

# 目录选择器改由常驻内核的后台线程执行：受限宿主下短生命周期 Python 子进程
# 会偶发 rc=5（无输出即被拦截），在已存活的 worker 进程内弹窗则完全稳定，
# 且不会阻塞 worker 主循环继续响应其它请求。
_PICK_LOCK = threading.Lock()
_PICK_STATE = {"running": False, "done": True, "dir": "", "error": "", "started": 0.0}


# 扫码登录二维码查询可能等待冷启动 20 秒，同样放到后台线程，
# 避免占住 worker 主循环导致「确认登录 / 关闭弹窗」排队无响应。
_QR_LOCK = threading.Lock()
_QR_STATE = {"running": False, "done": True, "result": None, "started": 0.0}


def _qr_worker(plat: str) -> None:
    try:
        from backend import monitor
        r = monitor.monitor_login_qr(plat)
        with _QR_LOCK:
            _QR_STATE.update({"running": False, "done": True, "result": r})
    except Exception as exc:
        with _QR_LOCK:
            _QR_STATE.update({"running": False, "done": True,
                              "result": {"ok": False, "loggedIn": False, "error": str(exc)[-600:]}})


def _pick_dir_worker(initial: str, title: str) -> None:
    try:
        from backend import pickdir
        chosen = pickdir.pick_dir(initial, title)
        with _PICK_LOCK:
            _PICK_STATE.update({"running": False, "done": True, "dir": str(chosen or ""), "error": ""})
    except Exception as exc:
        with _PICK_LOCK:
            _PICK_STATE.update({"running": False, "done": True, "dir": "", "error": str(exc)[-600:]})


def emit_factory(req_id, emit_out):
    def emit(data):
        emit_out.write(json.dumps({"id": req_id, "event": "progress", "data": data}, ensure_ascii=False) + "\n")
        emit_out.flush()
    return emit


def _warmup():
    """启动预热 + 自检：把「能否拉起外部程序」在用户操作之前就摸清楚。"""
    try:
        from backend import procs
        ffmpeg = ROOT / "runtime" / "ffmpeg.exe"
        if not ffmpeg.is_file():
            return
        code, out, err = procs.run([str(ffmpeg), "-version"], timeout=60, retries=8)
        ver = (out or "").splitlines()[0][:80] if out else (err or "")[:80]
        sys.stderr.write(f"[worker] ffmpeg warmup rc={code} {ver}\n")
        sys.stderr.flush()

        # 自检：分别以「只读」「读文件」「读+写文件」三种形态跑一次，
        # 用于定位宿主拦截到底卡在哪一步。
        probe_dir = ROOT / "data" / "fjkit" / "output" / "_selftest"
        probe_dir.mkdir(parents=True, exist_ok=True)
        src = ROOT / "data" / "fjkit" / "uploads"
        vids = sorted(src.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        cases = [("ver", [str(ffmpeg), "-version"])]
        if vids:
            v = str(vids[0])
            cases.append(("null", [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
                                   "-i", v, "-f", "null", "-"]))
            cases.append(("wav", [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
                                  "-i", v, "-vn", "-acodec", "pcm_s16le",
                                  str(probe_dir / "t.wav")]))
        for tag, cmd in cases:
            c, o, e = procs.run(cmd, timeout=120, retries=2)
            sys.stderr.write(f"[worker] selftest {tag} rc={c} err={(e or '')[:120]!r}\n")
            sys.stderr.flush()

        # 自检 2：同样的命令放到守护线程里跑（剪辑任务都是在线程里执行）
        if vids:
            v = str(vids[0])
            box = {}

            def _in_thread():
                box["r"] = procs.run([str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
                                      "-i", v, "-vn", "-acodec", "pcm_s16le",
                                      str(probe_dir / "t2.wav")], timeout=120, retries=2)
            t = threading.Thread(target=_in_thread, daemon=True)
            t.start()
            t.join(timeout=180)
            c, o, e = box.get("r", (-1, "", "线程未返回"))
            sys.stderr.write(f"[worker] selftest thread rc={c} err={(e or '')[:120]!r}\n")
            sys.stderr.flush()
    except Exception as exc:
        sys.stderr.write(f"[worker] ffmpeg warmup skipped: {exc}\n")
        sys.stderr.flush()


def main():
    stdin = sys.stdin
    stdout = sys.stdout
    _warmup()
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        req = None
        try:
            req = json.loads(line)
        except json.JSONDecodeError as je:
            # 忽略非协议行（如子进程误写 stdout/stderr 或管道残留），不打断常驻内核
            try:
                sys.stderr.write(f"[worker] skip bad line: {je.msg} col={je.col} head={line[:160]!r}\n")
                sys.stderr.flush()
            except Exception:
                pass
            continue
        try:
            if not isinstance(req, dict) or not isinstance(req.get("action"), str):
                sys.stderr.write(f"[worker] skip invalid envelope: {line[:160]!r}\n")
                sys.stderr.flush()
                continue
            req_id = req.get("id")
            action = req.get("action")
            payload = req.get("payload") or {}
            if action == "pick_dir_start":
                with _PICK_LOCK:
                    busy = bool(_PICK_STATE["running"]) and (time.time() - _PICK_STATE.get("started", 0) < 180)
                    if not busy:
                        _PICK_STATE.update({"running": True, "done": False, "dir": "", "error": "", "started": time.time()})
                if busy:
                    result = {"started": False, "busy": True}
                else:
                    threading.Thread(
                        target=_pick_dir_worker,
                        args=(str((payload or {}).get("initial") or ""),
                              str((payload or {}).get("title") or "选择保存目录")),
                        daemon=True,
                    ).start()
                    result = {"started": True}
            elif action == "pick_dir_result":
                with _PICK_LOCK:
                    result = dict(_PICK_STATE)
                    if result["done"]:
                        _PICK_STATE.update({"dir": "", "error": ""})
            elif action == "monitor_login_qr_start":
                with _QR_LOCK:
                    busy = bool(_QR_STATE["running"]) and (time.time() - _QR_STATE.get("started", 0) < 60)
                    if not busy:
                        _QR_STATE.update({"running": True, "done": False, "result": None, "started": time.time()})
                if busy:
                    result = {"started": False, "busy": True}
                else:
                    threading.Thread(
                        target=_qr_worker,
                        args=(str((payload or {}).get("plat") or "douyin"),),
                        daemon=True,
                    ).start()
                    result = {"started": True}
            elif action == "monitor_login_qr_result":
                with _QR_LOCK:
                    result = dict(_QR_STATE)
                    if result["done"]:
                        _QR_STATE.update({"result": None})
            elif action == "spawn_wx_engine":
                from backend import procs
                result = procs.spawn_wx_engine(
                    str((payload or {}).get("exe") or ""),
                    str((payload or {}).get("cwd") or ""),
                )
            else:
                fn = None
                order = ("shortcut", "studio", "caption", "wx_dl", "vtranslate", "fjkit", "funasr_asr", "sysclip", "monitor", "scripts", "guanliu") if action in STUDIO_PRIORITY else ("shortcut", "sysclip", "monitor", "scripts", "guanliu", "caption", "wx_dl", "vtranslate", "fjkit", "funasr_asr", "studio")
                for mod_name in order:
                    if mod_name == "guanliu":
                        fn = getattr(g, action, None)
                    else:
                        try:
                            mod = __import__(f"backend.{mod_name}", fromlist=[mod_name])
                            fn = getattr(mod, action, None)
                        except Exception:
                            fn = None
                    if fn is not None:
                        break
                if fn is None:
                    raise AttributeError(f"未知内核操作：{action}")
                if action == "download":
                    result = fn(payload, emit_factory(req_id, stdout))
                elif isinstance(payload, dict):
                    try:
                        result = fn(**payload)
                    except TypeError as te:
                        # 仅在「不接收关键字参数」时回退整包字典，避免掩盖真实参数契约错误
                        if "unexpected keyword argument" in str(te) or "positional arguments" in str(te) and "keyword" in str(te):
                            result = fn(payload)
                        else:
                            raise
                else:
                    result = fn(payload)
            stdout.write(json.dumps({"id": req_id, "ok": True, "result": result}, ensure_ascii=False) + "\n")
            stdout.flush()
        except Exception as exc:
            stdout.write(json.dumps({
                "id": (req or {}).get("id"),
                "ok": False,
                "error": str(exc)[-800:],
            }, ensure_ascii=False) + "\n")
            stdout.flush()
            traceback.print_exc(file=sys.stderr)
            sys.stderr.flush()


if __name__ == "__main__":
    main()
