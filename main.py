"""Entry point for AddressMapper (used both when running from source and when
frozen into a single Windows .exe by PyInstaller)."""

from addressmapper.app import main

if __name__ == "__main__":
    main()
