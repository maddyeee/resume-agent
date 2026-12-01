#!/bin/bash
# Resume Agent installer for Mac: double-click this file. It runs install.sh in this folder.
# Options are passed through, e.g. from a terminal:  ./install.command --dry-run
cd "$(dirname "$0")" || exit 1
bash ./install.sh "$@"
status=$?
echo
if [ "$status" -eq 0 ]; then
  echo "Setup finished."
else
  echo "Setup stopped before everything was done. It is safe to run it again."
fi
# With --yes nobody is watching the window, so do not wait for a key.
case " $* " in *" --yes "*|*" -y "*) exit "$status" ;; esac
read -r -p "Press Return to close this window. " _
exit "$status"
