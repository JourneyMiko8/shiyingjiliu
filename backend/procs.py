"""统一的外部命令执行封装。

受限宿主环境（受限沙箱、安全软件、会话资源紧张）会成片地阻断对某个可执行文件的调用，
表现为：进程被创建后立即以退出码 5（Windows ERROR_ACCESS_DENIED）结束，且 stdout/stderr 全空。
真实业务错误（参数非法、文件损坏等）则一定会带 stderr，不会命中该特征。

实测规律（Windows 受限宿主）：
  - 全新进程拉起同一条命令通常正常；
  - 一旦某个长驻进程被宿主「盯上」，它在后续很长时间内持续被拒，且密集重试会自我维持；
  - 同一时刻其它新进程往往仍可正常拉起该程序。

因此这里的策略是：
  1) 有 stderr → 立即返回，不浪费重试时间；
  2) 正常路径：长驻进程直接执行（零额外开销）；
  3) 命中「阻断特征」→ 改由**一次性执行器进程**执行（每次都是全新身份），
     并配合长退避，给宿主喘息窗口。
另附降级创建方式（去掉 CREATE_NO_WINDOW、经 cmd.exe 转发），覆盖部分 EDR 的直接拦截。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
LOG_DIR = Path(__file__).resolve().parent.parent / "data"

# 宿主拦截特征：Windows ERROR_ACCESS_DENIED(5) / 进程根本起不来(-1)
BLOCK_CODES = (5, -1)
# 「疑似被宿主阻断」的总等待上限（秒）
# 取值偏短：宿主对长驻进程的阻断不会自行恢复，密集重试反而延长阻断；
# 尽快失败并交给服务端重启内核、重放请求，才是有效路径。
BLOCK_BUDGET_S = 20.0
# 其它异常的短预算（秒）
NORMAL_BUDGET_S = 20.0
# 同时在跑的外部命令上限：受限宿主对进程创建速率敏感，密集并发 spawn 容易触发成片阻断
MAX_CONCURRENT = 2
_SLOT = threading.Semaphore(MAX_CONCURRENT)

# 一次性执行器脚本：在全新解释器进程里执行命令并把结果以 JSON 回传
_HELPER = (
    "import json,subprocess,sys;"
    "c=json.loads(sys.argv[1]);"
    "p=subprocess.run(c['cmd'],capture_output=True,text=True,encoding='utf-8',errors='ignore',"
    "stdin=subprocess.DEVNULL,creationflags=0x08000000,timeout=c['t']);"
    "sys.stdout.write(json.dumps({'rc':p.returncode,'out':p.stdout or '','err':p.stderr or ''},ensure_ascii=False))"
)


def _log(line: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / "procs-error.log", "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {line}\n")
    except Exception:
        pass


def _variants(kw: dict, cmd):
    """降级创建方式列表：标准 → 无 CREATE_NO_WINDOW → cmd.exe 转发。"""
    out = [dict(kw, creationflags=kw.get("creationflags", CREATE_NO_WINDOW))]
    if out[0].get("creationflags"):
        k2 = dict(kw)
        k2.pop("creationflags", None)
        out.append(k2)
    if isinstance(cmd, (list, tuple)) and cmd:
        shell_cmd = subprocess.list2cmdline([str(x) for x in cmd])
        out.append(dict(kw, creationflags=kw.get("creationflags", CREATE_NO_WINDOW),
                        args=["cmd.exe", "/d", "/s", "/c", shell_cmd]))
    return out


def _spawn(cmd, timeout: int, kw: dict, use_variants: bool = True):
    """返回 (returncode, stdout, stderr)。"""
    attempts = _variants(kw, cmd) if use_variants else [dict(kw, creationflags=kw.get("creationflags", CREATE_NO_WINDOW))]
    first = None
    for opts in attempts:
        args = opts.get("args", cmd)
        rest = {k: v for k, v in opts.items() if k != "args"}
        try:
            with _SLOT:
                p = subprocess.run(args, timeout=timeout, **rest)
            code, out, err = p.returncode, p.stdout or "", p.stderr or ""
        except Exception as exc:
            code, out, err = -1, "", f"子进程启动失败：{exc}"
        if code == 0:
            return code, out, err
        if err.strip():
            # 有真实错误输出 → 立即返回，不浪费重试时间
            return code, out, err
        if first is None:
            first = (code, out, err)
    return first or (1, "", "")


def _spawn_via_helper(cmd, timeout: int):
    """改由一次性执行器进程拉起目标命令。

    受限宿主一旦锁定某个长驻进程，新起的进程往往不受影响；用全新身份执行可绕开该状态。
    """
    payload = json.dumps({"cmd": [str(x) for x in cmd], "t": int(max(1, timeout))}, ensure_ascii=False)
    try:
        with _SLOT:
            p = subprocess.run([sys.executable, "-I", "-c", _HELPER, payload],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="ignore", stdin=subprocess.DEVNULL,
                               creationflags=CREATE_NO_WINDOW, timeout=timeout + 60)
        raw = (p.stdout or "").strip()
        if not raw:
            return -1, "", f"执行器进程无输出（rc={p.returncode}）"
        data = json.loads(raw.splitlines()[-1])
        return int(data.get("rc", -1)), data.get("out", ""), data.get("err", "")
    except Exception as exc:
        return -1, "", f"执行器进程失败：{exc}"


_DETACH_HELPER = (
    "import json,subprocess,sys;"
    "c=json.loads(sys.argv[1]);"
    "f=open(c['log'],'ab');"
    "p=subprocess.Popen(c['cmd'],cwd=c['cwd'],stdin=subprocess.DEVNULL,stdout=f,stderr=f,"
    "creationflags=0x08000000|0x00000200);"  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    "f.close();"
    "sys.stdout.write(json.dumps({'pid':p.pid}))"
)


def spawn_detached(cmd, cwd=None, log=None) -> dict:
    """以全新一次性执行器拉起长期驻留子进程（如视频号引擎）。

    常驻内核直接 spawn 长驻 exe 在受限宿主下会持续返回 exit=5 且无输出；
    由全新 python -I 进程创建并脱离父进程后，目标进程可独立存活。
    """
    log_path = str(log or (LOG_DIR / "detached.log"))
    payload = json.dumps({
        "cmd": [str(x) for x in cmd],
        "cwd": str(cwd or ""),
        "log": log_path,
    }, ensure_ascii=False)
    try:
        p = subprocess.run(
            [sys.executable, "-I", "-c", _DETACH_HELPER, payload],
            capture_output=True, text=True, encoding="utf-8", errors="ignore",
            stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, timeout=30,
        )
        raw = (p.stdout or "").strip()
        if not raw:
            err_tail = (p.stderr or "")[-160:]
            # 受限宿主会永久拒绝某个长驻进程再创建子进程（rc=5 且无任何错误输出）。
            # 把该特征透传给服务端：服务端据此重启常驻内核并重放本次启动请求。
            if p.returncode in BLOCK_CODES and not err_tail.strip():
                return {"ok": False, "pid": 0,
                        "error": f"SY_HOST_BLOCKED: 分离启动器被系统安全策略暂时拦截（rc={p.returncode}）"}
            return {"ok": False, "pid": 0, "error": f"分离启动器无输出（rc={p.returncode}，{err_tail}）"}
        data = json.loads(raw.splitlines()[-1])
        return {"ok": True, "pid": int(data.get("pid") or 0), "log": log_path}
    except Exception as exc:
        return {"ok": False, "pid": 0, "error": str(exc)[-300:]}


def spawn_wx_engine(exe: str, cwd: str) -> dict:
    return spawn_detached([exe], cwd=cwd, log=LOG_DIR / "wx-engine-stdout.log")


def _backoff(attempt: int) -> float:
    """越往后间隔越长：2 → 3 → 5 → 8 → 12 → 16 → 20 …（上限 20s）。"""
    return min(2.0 * (1.5 ** (attempt // 2)), 20.0)


def run(cmd, timeout: int = 7200, text: bool = True, retries: int = 24, **kw):
    """执行外部命令，返回 (returncode, stdout, stderr)。"""
    kw.setdefault("stdin", subprocess.DEVNULL)
    kw.setdefault("capture_output", True)
    if text:
        kw.setdefault("text", True)
        kw.setdefault("encoding", "utf-8")
        kw.setdefault("errors", "ignore")
    code, out, err = 1, "", ""
    t0 = time.time()
    attempt = 0
    helper = False
    while True:
        if helper:
            code, out, err = _spawn_via_helper(cmd, timeout)
        else:
            # 早期允许降级创建方式，后期只用标准创建，避免密集 spawn 加剧宿主阻断
            code, out, err = _spawn(cmd, timeout, kw, use_variants=attempt < 3)
        if code == 0:
            return code, out, err
        if err.strip():
            return code, out, err
        elapsed = time.time() - t0
        budget = BLOCK_BUDGET_S if code in BLOCK_CODES else NORMAL_BUDGET_S
        if attempt >= retries or elapsed >= budget:
            break
        if code in BLOCK_CODES and not helper:
            # 被宿主盯上：改走一次性执行器通道，并给一次较长冷却
            helper = True
            _log(f"[switch-to-helper] cmd={cmd[0] if cmd else '?'} after {attempt} direct attempts")
            time.sleep(3.0)
            attempt += 1
            continue
        time.sleep(_backoff(attempt))
        attempt += 1
    exe = cmd[0] if cmd else "?"
    if code in BLOCK_CODES:
        # 哨兵：服务端据此判定「宿主阻断了外部程序调用」，重启常驻内核并重放请求。
        # 受限宿主一旦盯上某个长驻进程，密集重试不会自愈，只有换新进程才有效。
        note = (f"SY_HOST_BLOCKED: 系统安全策略暂时拦截了外部程序调用（{exe}），"
                f"已自动重试 {attempt} 次仍未放行；请将本程序目录加入杀毒软件的信任列表后重试")
    else:
        note = f"(外部命令退出码 {code}，无错误输出；已重试 {attempt} 次；命令={exe})"
    _log(f"[give-up] rc={code} attempts={attempt} elapsed={time.time()-t0:.0f}s cmd={cmd}")
    return code, out, err or note
