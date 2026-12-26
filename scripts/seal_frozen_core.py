#!/usr/bin/env python3
"""Re-seal FROZEN_CORE.lock. Run only for a deliberate, reviewed change to the verification core."""

from mathfax_agent.storage.frozen_lock import write_lock

if __name__ == "__main__":
    print(write_lock())
