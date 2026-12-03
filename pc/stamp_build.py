"""CI helper: put the GitHub run number into pc_app.py so the running exe shows which build it is."""
import os
import pathlib

p = pathlib.Path(__file__).with_name("pc_app.py")
n = os.environ.get("GITHUB_RUN_NUMBER", "dev")
src = p.read_text(encoding="utf-8")
assert 'BUILD = "dev"' in src, "BUILD marker not found"
p.write_text(src.replace('BUILD = "dev"', f'BUILD = "{n}"', 1), encoding="utf-8")
print("stamped build", n)
