"""视频号监听期间的 Windows 系统代理托管（winreg，无需管理员/reg.exe）。"""
from __future__ import annotations
import json
import os
import sys
import winreg

KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


def read_all():
    k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY_PATH, 0, winreg.KEY_READ)
    out = {}
    for name in ("ProxyEnable", "ProxyServer", "AutoConfigURL"):
        try:
            out[name] = winreg.QueryValueEx(k, name)[0]
        except Exception:
            out[name] = None
    winreg.CloseKey(k)
    return out


def write_val(name, value, typ):
    k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY_PATH, 0, winreg.KEY_ALL_ACCESS)
    try:
        if value is None:
            try:
                winreg.DeleteValue(k, name)
            except Exception:
                pass
        else:
            winreg.SetValueEx(k, name, 0, typ, value)
    finally:
        winreg.CloseKey(k)


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "get"
    backup = sys.argv[2] if len(sys.argv) > 2 else ""
    if action == "get":
        print(json.dumps(read_all(), ensure_ascii=False))
    elif action == "set":
        if backup and not os.path.isfile(backup):
            with open(backup, "w", encoding="utf-8") as fh:
                json.dump(read_all(), fh, ensure_ascii=False)
        write_val("ProxyEnable", 1, winreg.REG_DWORD)
        write_val("ProxyServer", "127.0.0.1:2025", winreg.REG_SZ)
        print(json.dumps(read_all(), ensure_ascii=False))
    elif action == "restore":
        if backup and os.path.isfile(backup):
            try:
                with open(backup, "r", encoding="utf-8-sig") as fh:
                    prev = json.load(fh)
                write_val("ProxyEnable", int(prev.get("ProxyEnable") or 0), winreg.REG_DWORD)
                write_val("ProxyServer", prev.get("ProxyServer"), winreg.REG_SZ)
                write_val("AutoConfigURL", prev.get("AutoConfigURL"), winreg.REG_SZ)
            except Exception:
                pass
            try:
                os.unlink(backup)
            except Exception:
                pass
        print(json.dumps(read_all(), ensure_ascii=False))
    elif action == "off":
        write_val("ProxyEnable", 0, winreg.REG_DWORD)
        write_val("ProxyServer", None, winreg.REG_SZ)
        print(json.dumps(read_all(), ensure_ascii=False))


if __name__ == "__main__":
    main()
