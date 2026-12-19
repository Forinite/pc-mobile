"""Which app this is. One code base, two PC apps that run completely separately (own settings folder, own start-with-Windows entry,
own single-instance lock, own pairing text, own window and exe):

  remote  PC Remote 2   run pc_app.py        the phone controls the PC
  pilot   PC Pilot      run pc_pilot.py      the same, plus the AI assistant (AI tab, `ai:` command)

pc_pilot.py sets PCR_EDITION=pilot before pc_app is imported. Nothing else decides this, so the two can be installed side by side and
used at the same time on one PC (each pairs with its own phone app, which has its own Android package).
"""
import os

EDITIONS = {
    "remote": {"name": "PC Remote", "title": "PC Remote 2", "cfg": "PCRemote2", "run": "PCRemote2", "prefix": "pcr2.", "version": "0.20", "ai": False},
    "pilot": {"name": "PC Pilot", "title": "PC Pilot", "cfg": "PCPilot", "run": "PCPilot", "prefix": "pcp1.", "version": "1.2", "ai": True},
}


def current():
    return dict(EDITIONS.get(os.environ.get("PCR_EDITION", "remote"), EDITIONS["remote"]))
