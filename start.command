#!/bin/bash
# Resume Agent: double-click to start (Mac). The Desktop shortcut made by the installer runs this file.
cd "$(dirname "$0")" || exit 1

if [ -x .venv/bin/python ]; then
  .venv/bin/python start.py "$@"
  status=$?
else
  echo "Resume Agent is not set up on this computer yet."
  echo "Double-click install.command in this folder first:"
  echo "  $(pwd)"
  status=1
fi

if [ "$status" -ne 0 ]; then
  echo
  read -r -p "Press Return to close this window. " _
fi
exit "$status"
