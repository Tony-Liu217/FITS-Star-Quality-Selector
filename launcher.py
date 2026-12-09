"""Divert frozen workers first; double-click opens GUI, flags keep CLI support."""
import multiprocessing


def hide_own_console():
    # A console build preserves existing BAT/CLI automation. Hide the console
    # only when all attached processes are this executable (onefile bootloader
    # plus child); never hide a terminal the user launched us from.
    import os
    import sys
    if os.name != 'nt' or not getattr(sys, 'frozen', False):
        return
    try:
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetConsoleWindow.restype = wintypes.HWND
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        pids = (wintypes.DWORD * 32)()
        count = kernel.GetConsoleProcessList(pids, len(pids))
        if not 0 < count <= len(pids):
            return
        for pid in pids[:count]:
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return
            try:
                size = wintypes.DWORD(32768)
                name = ctypes.create_unicode_buffer(size.value)
                if not kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
                    return
                if os.path.normcase(name.value) != os.path.normcase(sys.executable):
                    return
            finally:
                kernel.CloseHandle(handle)
        window = kernel.GetConsoleWindow()
        if window:
            ctypes.windll.user32.ShowWindow(window, 0)
    except (AttributeError, OSError):
        pass


if __name__ == '__main__':
    multiprocessing.freeze_support()
    import sys
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    args = sys.argv[1:]
    gui_mode = '--gui' in args or not any(arg.startswith('--') for arg in args)
    if gui_mode:
        hide_own_console()
        from gui import main
        folders = [arg for arg in args if arg != '--gui']
        sys.exit(main(folders[0] if folders else None))
    from fits_quality import main
    sys.exit(main([arg for arg in args if arg != '--cli']))
