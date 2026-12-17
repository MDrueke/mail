#!/usr/bin/env bash
# Probe: what Back does with a list open in the welcome screen's account form,
# sent as a key the way three-button navigation sends it and as an edge swipe,
# and what it does in the form without a list (#1055).
# Usage: popup-back-probe.sh OUT NAME=APK...
set -uo pipefail
out="$1"
shift
package=com.flectar.mail
activity="$package/.FlectarActivity"
here="$(cd "$(dirname "$0")" && pwd)"
ocr() { python3 "$here/ocr.py" "$@"; }
mkdir -p "$out"

{
  adb shell getprop ro.build.version.sdk
  adb shell wm size
  adb shell wm density
  adb shell settings get secure navigation_mode
  adb shell cmd overlay list | grep -i navbar
} > "$out/device.txt" 2>&1
adb shell settings put global hide_error_dialogs 1 > /dev/null 2>&1 || true
# Gesture navigation, so an edge swipe is Back. A Back key works the same in
# every navigation mode.
adb shell cmd overlay enable-exclusive --category com.android.internal.systemui.navbar.gestural \
  >> "$out/device.txt" 2>&1 || true
sleep 5
echo "navigation mode after the switch: $(adb shell settings get secure navigation_mode | tr -d '\r')" >> "$out/device.txt"
density=$(adb shell wm density | tr -d '\r' | sed -n 's/.*: \([0-9]*\)$/\1/p' | tail -1)
scale=$(( ${density:-420} * 100 / 160 ))
size=$(adb shell wm size | tr -d '\r' | sed -n 's/.*: \([0-9]*x[0-9]*\)$/\1/p' | tail -1)
width=${size%x*}
height=${size#*x}
width=${width:-1080}
height=${height:-2400}

log() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$dir/steps.txt"; }
result() { echo "$name: $*" | tee -a "$out/result.txt"; }

dismiss_anr() {
  local bounds
  adb shell uiautomator dump /sdcard/anr.xml > /dev/null 2>&1
  bounds=$(adb shell cat /sdcard/anr.xml 2>/dev/null \
    | grep -o 'text="Wait"[^>]*bounds="[^"]*"' | grep -o 'bounds="[^"]*"' | tr -dc '0-9,[]')
  if [ -n "$bounds" ]; then
    read -r x1 y1 x2 y2 <<< "$(echo "$bounds" | tr '[],' '   ')"
    log "answering Wait on a dialog at $bounds"
    adb shell input tap $(((x1 + x2) / 2)) $(((y1 + y2) / 2))
    sleep 2
  fi
}

shot() {
  dismiss_anr
  last="$dir/$1.png"
  rm -f "$last".*
  adb exec-out screencap -p > "$last"
  ocr lines "$last" > "$dir/$1.txt" 2>&1
  adb shell dumpsys input_method 2>/dev/null | tr -d '\r' \
    | grep -E 'mInputShown|mImeWindowVis|isInputShown|mRequestedShowExplicitly' > "$dir/$1.ime.txt" 2>&1
}

tap() {
  dismiss_anr
  log "tap $1 $2${3:+ ($3)}"
  adb shell input tap "$1" "$2"
}

tap_text() {
  local point
  if ! point=$(ocr find "$last" "$1" "${2:-1}"); then
    log "not found: $1"
    return 1
  fi
  tap $point "$1"
}

step() {
  local i
  for i in 1 2 3; do
    tap_text "$1" || return 1
    sleep 4
    shot "$3"
    ocr find "$last" "$2" > /dev/null && return 0
    log "no '$2' after tapping '$1' (attempt $i)"
  done
  return 1
}

# The resumed activity. Captured whole before anyone greps it: a grep that
# quits early would stop dumpsys with SIGPIPE, which pipefail reports.
front() {
  local all
  all=$(adb shell dumpsys activity activities | tr -d '\r')
  echo "$all" | grep -E 'topResumedActivity|mResumedActivity' | head -n 1 | sed 's/^ *//'
}

in_front() {
  local top
  top=$(front)
  [[ "$top" == *"$activity"* ]]
}

keyboard_up() { ocr imehide "$last" > /dev/null; }

# The list of the IMAP encryption select is open: only it shows this word.
list_open() { ocr find "$last" "unencrypted" > /dev/null; }

# What the screen shows: the app's screen when the app is in front, and
# whether the list is open over it.
screen() {
  local top where="an unknown screen"
  top=$(front)
  if [[ "$top" != *"$activity"* ]]; then
    echo "the app is closed, in front: ${top:-nothing}"
    return
  fi
  if ocr find "$last" "IMAP encryption" > /dev/null || ocr find "$last" "Connect a mail account" > /dev/null \
    || ocr find "$last" "Email address" > /dev/null; then
    where="the account form"
  elif ocr find "$last" "Connect another provider" > /dev/null || ocr find "$last" "Import accounts and mail" > /dev/null; then
    where="the welcome page"
  fi
  if list_open; then
    echo "the app stays on $where, the list open"
  else
    echo "the app stays on $where"
  fi
}

# fresh NAME: the app started anew on its welcome page.
fresh() {
  local i
  adb shell am force-stop "$package" > /dev/null 2>&1
  sleep 2
  adb shell am start -W -n "$activity" > /dev/null 2>&1
  for i in $(seq 1 12); do
    sleep 5
    shot "$1"
    ocr find "$last" "Connect another provider" > /dev/null && return 0
  done
  log "no welcome page after starting the app"
  return 1
}

key_back() {
  dismiss_anr
  log "Back key"
  adb shell input keyevent KEYCODE_BACK
  sleep 5
}

# An edge swipe from the left, which gesture navigation takes as Back.
gesture_back() {
  dismiss_anr
  local y=$((height / 2))
  log "Back swipe from the left edge at y $y"
  adb shell input swipe 3 "$y" $((width * 55 / 100)) "$y" 300
  sleep 5
}

# label_at: the IMAP encryption label is in the last shot, and with "high"
# in the upper part of the screen, so its list has room under it. Sets x
# and y.
label_at() {
  local point
  point=$(ocr find "$last" "IMAP encryption") || return 1
  read -r x y <<< "$point"
  [ "${1:-}" != high ] || [ "$y" -lt $((height * 70 / 100)) ]
}

# open_list NAME: the account form scrolled to its encryption settings, with
# the list of the IMAP select open. A mouse wheel scrolls the form without
# touching its fields, and a drag does if the wheel doesn't.
open_list() {
  local i
  x=0
  y=0
  for i in 1 2 3 4 5 6 7 8; do
    label_at high && break
    if [ "$i" -le 4 ]; then
      log "wheel down over the form (attempt $i)"
      adb shell input mouse scroll $((width / 2)) $((height / 2)) --axis VSCROLL,-6 > /dev/null 2>&1
    else
      log "drag the form up (attempt $i)"
      adb shell input swipe $((width / 2)) $((height * 70 / 100)) $((width / 2)) $((height * 45 / 100)) 900
    fi
    sleep 3
    shot "$1-scroll-$i"
  done
  # At the end of the form the label may stay lower.
  label_at || { log "no IMAP encryption on screen"; return 1; }
  for i in 1 2 3; do
    tap "$x" $((y + 30 * scale / 100)) "the IMAP encryption select"
    sleep 3
    shot "$1"
    list_open && return 0
    log "no list after tapping the select (attempt $i)"
  done
  return 1
}

# back_in WHAT HOW NAME: one Back where the last shot is, and what it left.
back_in() {
  "${2}_back"
  shot "$3"
  result "$2 Back in $1: $(screen)"
}

probe() {
  local apk=$1 how
  adb uninstall "$package" > /dev/null 2>&1 || true
  if ! adb install -r "$apk" > "$dir/install.txt" 2>&1; then
    result "install failed"
    return
  fi
  adb shell pm grant "$package" android.permission.POST_NOTIFICATIONS > /dev/null 2>&1 || true
  adb logcat -c
  adb shell am start -W -n "$activity" > /dev/null 2>&1
  sleep 25
  adb shell am force-stop com.google.android.apps.nexuslauncher > /dev/null 2>&1 || true
  sleep 3
  for how in key gesture; do
    log "== Back as $how"
    if fresh "$how-01-welcome" && step "Connect another provider" "Connect a mail account" "$how-02-form" \
      && open_list "$how-03-list"; then
      back_in "the account form with the list open" "$how" "$how-04-list-back"
      if in_front && ! list_open && ocr find "$last" "IMAP encryption" > /dev/null; then
        back_in "the account form after that" "$how" "$how-05-form-back"
      fi
    else
      result "$how: the list did not open"
    fi

    if fresh "$how-06-welcome" && step "Connect another provider" "Connect a mail account" "$how-07-form"; then
      back_in "the account form without a list" "$how" "$how-08-form-back"
    else
      result "$how: the account form did not open"
    fi
  done
}

echo "api $(adb shell getprop ro.build.version.sdk | tr -d '\r'), navigation mode $(adb shell settings get secure navigation_mode | tr -d '\r')" >> "$out/result.txt"
for spec in "$@"; do
  name="${spec%%=*}"
  dir="$out/$name"
  mkdir -p "$dir"
  probe "${spec#*=}"
  adb logcat -d > "$dir/logcat.txt"
  grep -n -i -E "panicked|fatal signal|AndroidRuntime: FATAL|OnBackInvoked|finish_activity|ImeTracker" "$dir/logcat.txt" \
    | head -80 > "$dir/logcat-highlights.txt"
done
exit 0
