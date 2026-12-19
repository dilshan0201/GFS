import logging, multiprocessing, sys, traceback

if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        if "--selftest" in sys.argv:
            from core.selftest import main as selftest
            sys.exit(selftest())
        from core.ui import main
        main()
    except SystemExit:
        raise
    except Exception:
        try:
            from core.paths import log_dir
            (log_dir() / "crash.txt").write_text(traceback.format_exc(), encoding="utf8")
        except Exception:
            pass
        raise
