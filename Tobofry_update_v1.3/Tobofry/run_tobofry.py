"""Start Tobofry (used by PyInstaller, and for running from source: python run_tobofry.py)."""
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from tobofry.app import main

    main()
