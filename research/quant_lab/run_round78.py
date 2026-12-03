"""Run PREREG78 once: PREREG77 with the owner's stricter plan rule (add money only when the account is up).

Reported only (0 trials). Writes results/round78.json.
"""
import run_round77 as R77

if __name__ == "__main__":
    R77.main("PREREG78", need_profit=True)
