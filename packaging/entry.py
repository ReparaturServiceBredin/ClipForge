"""PyInstaller-Einstiegspunkt (gleiches Programm für GUI- und CLI-Exe)."""
import multiprocessing
import sys

from clipforge.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
