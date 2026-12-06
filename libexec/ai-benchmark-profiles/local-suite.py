#!/usr/bin/python3
"""Execute the installed local benchmark queue profile."""
import runpy

runpy.run_path("/usr/local/libexec/ai_local_queue_profile.py", run_name="__main__")
