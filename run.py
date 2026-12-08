"""Start AI Automation Agent at http://127.0.0.1:8000.

  python run.py                    start the app
  python run.py --new-owner-code   replace a lost or leaked owner access code
"""
import sys

import uvicorn

if __name__ == "__main__":
    if "--new-owner-code" in sys.argv:
        from app import db
        db.init()
        db.ensure_owner(reset=True)
        print("New owner code saved in", db.data_dir() / "OWNER-CODE.txt")
    else:
        uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
