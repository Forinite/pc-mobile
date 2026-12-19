"""PC Pilot: the AI edition. Same program as pc_app.py, started as its own app (own settings, own exe, own pairing). See edition.py."""
import os

os.environ["PCR_EDITION"] = "pilot"
import pc_app

if __name__ == "__main__":
    pc_app.main()
