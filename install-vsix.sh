#!/usr/bin/env bash
# Build once and install Moade into all detected supported editors
# (Visual Studio Code, Cursor, and Antigravity IDE).

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PACKAGE_JSON="$ROOT_DIR/package.json"
PACKAGE_NAME="$(node -p "require(process.argv[1]).name" "$PACKAGE_JSON")"
PACKAGE_VERSION="$(node -p "require(process.argv[1]).version" "$PACKAGE_JSON")"
EXTENSION_ID="$(node -p "const p=require(process.argv[1]); p.publisher + '.' + p.name" "$PACKAGE_JSON")"

usage() {
  cat <<'USAGE'
Usage: bash install-vsix.sh [--check] [--selfcontained] [--skip-python]

Build once and install the Moade VSIX into every detected supported editor
(VS Code, Cursor, and Antigravity IDE). Each installation is verified through
that editor's CLI.

  --check           Do not build or install. Report whether every detected
                    editor currently reports the expected Moade extension.
  --selfcontained   Embed platform-specific Python site-packages inside the
                    VSIX (larger archive; bound to current OS/CPU/Python).
                    Default builds the lean cross-platform VSIX.
  --skip-python     Skip provisioning ~/.venvs/moade-extension when building
                    the default lean VSIX.
USAGE
}

CHECK_ONLY=0
SELFCONTAINED=0
SKIP_PYTHON=0

while (( $# > 0 )); do
  case "$1" in
    --check)
      CHECK_ONLY=1
      ;;
    --selfcontained)
      SELFCONTAINED=1
      ;;
    --skip-python)
      SKIP_PYTHON=1
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      usage >&2
      exit 2
      ;;
  esac
  shift
done

if (( SELFCONTAINED )); then
  VSIX_FILE="$ROOT_DIR/dist/${PACKAGE_NAME}-${PACKAGE_VERSION}-selfcontained.vsix"
  BUILD_ARGS=(--selfcontained)
else
  VSIX_FILE="$ROOT_DIR/dist/${PACKAGE_NAME}-${PACKAGE_VERSION}.vsix"
  BUILD_ARGS=()
fi

EDITOR_NAMES=()
EDITOR_BINARIES=()

add_editor() {
  local name="$1"
  local binary="$2"
  local existing

  if [[ -n "${EDITOR_BINARIES[*]-}" ]]; then
    for existing in "${EDITOR_BINARIES[@]}"; do
      if [[ "$existing" == "$binary" ]]; then
        return
      fi
    done
  fi

  EDITOR_NAMES+=("$name")
  EDITOR_BINARIES+=("$binary")
}

find_cli() {
  local command_name="$1"
  command -v "$command_name" 2>/dev/null || true
}

VSCODE_APP_CLI="/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"
VSCODE_CLI="$(find_cli code)"
if [[ -n "$VSCODE_CLI" ]]; then
  add_editor "VS Code" "$VSCODE_CLI"
elif [[ -x "$VSCODE_APP_CLI" ]]; then
  add_editor "VS Code" "$VSCODE_APP_CLI"
fi

CURSOR_APP_CLI="/Applications/Cursor.app/Contents/Resources/app/bin/cursor"
CURSOR_CLI="$(find_cli cursor)"
if [[ -n "$CURSOR_CLI" ]]; then
  add_editor "Cursor" "$CURSOR_CLI"
elif [[ -x "$CURSOR_APP_CLI" ]]; then
  add_editor "Cursor" "$CURSOR_APP_CLI"
fi

ANTIGRAVITY_APP_CLI="/Applications/Antigravity IDE.app/Contents/Resources/app/bin/antigravity-ide"
ANTIGRAVITY_CLI="$(find_cli antigravity-ide)"
if [[ -n "$ANTIGRAVITY_CLI" ]]; then
  add_editor "Antigravity IDE" "$ANTIGRAVITY_CLI"
elif [[ -x "$ANTIGRAVITY_APP_CLI" ]]; then
  add_editor "Antigravity IDE" "$ANTIGRAVITY_APP_CLI"
fi

if (( ${#EDITOR_BINARIES[@]} == 0 )); then
  echo "No supported editor CLI was found (VS Code, Cursor, or Antigravity IDE)." >&2
  exit 1
fi

editor_extension_status() {
  local editor_cli="$1"
  local listed_extensions
  local cli_status
  local match_status

  if listed_extensions="$("$editor_cli" --list-extensions --show-versions 2>&1)"; then
    cli_status=0
  else
    cli_status=$?
  fi

  if printf '%s\n' "$listed_extensions" | awk \
    -v extension_id="$EXTENSION_ID" \
    -v extension_version="$PACKAGE_VERSION" '
      BEGIN {
        id = tolower(extension_id)
        expected = id "@" tolower(extension_version)
      }
      {
        entry = tolower($1)
        sub(/\r$/, "", entry)
        if (entry == expected) {
          exact = 1
        }
        if (entry == id) {
          id_only = 1
        }
      }
      END {
        if (exact) {
          exit 0
        }
        if (id_only) {
          exit 2
        }
        exit 1
      }
    '; then
    match_status=0
  else
    match_status=$?
  fi

  if [[ "$match_status" -eq 0 || "$match_status" -eq 2 ]]; then
    if [[ "$cli_status" -ne 0 ]]; then
      printf 'Warning: %s exited %s after reporting %s; treating the listing as verified.\n' \
        "$editor_cli" "$cli_status" "$EXTENSION_ID" >&2
    fi
    return "$match_status"
  fi

  if [[ "$cli_status" -ne 0 ]]; then
    printf 'Could not query extensions through %s:\n%s\n' "$editor_cli" "$listed_extensions" >&2
  fi

  return 1
}

report_status() {
  local editor_name="$1"
  local editor_cli="$2"
  local status

  if editor_extension_status "$editor_cli"; then
    echo "  OK  $editor_name: $EXTENSION_ID@$PACKAGE_VERSION"
    return 0
  else
    status=$?
  fi

  if [[ "$status" -eq 2 ]]; then
    echo "  OK  $editor_name: $EXTENSION_ID (the CLI did not report a version)"
    return 0
  fi

  echo "  FAIL  $editor_name: $EXTENSION_ID was not reported" >&2
  return 1
}

if (( CHECK_ONLY )); then
  echo "Checking Moade installation in detected editors:"
  CHECK_FAILURES=0
  for i in "${!EDITOR_BINARIES[@]}"; do
    if ! report_status "${EDITOR_NAMES[$i]}" "${EDITOR_BINARIES[$i]}"; then
      CHECK_FAILURES=1
    fi
  done
  exit "$CHECK_FAILURES"
fi

if (( ! SELFCONTAINED && ! SKIP_PYTHON )); then
  if command -v python3 >/dev/null 2>&1; then
    echo "Ensuring managed Python runtime (~/.venvs/moade-extension)..."
    node "$ROOT_DIR/scripts/setup-python.js" || echo "Note: Python venv setup skipped or failed; system python3 will be used."
  fi
fi

echo "Building VSIX once..."
if (( ${#BUILD_ARGS[@]} > 0 )); then
  node "$ROOT_DIR/scripts/build-vsix.js" "${BUILD_ARGS[@]}"
else
  node "$ROOT_DIR/scripts/build-vsix.js"
fi

if [[ ! -f "$VSIX_FILE" ]]; then
  echo "VSIX build completed without creating $VSIX_FILE." >&2
  exit 1
fi

INSTALL_FAILURES=0
INSTALLED_EDITORS=()

for i in "${!EDITOR_BINARIES[@]}"; do
  EDITOR_NAME="${EDITOR_NAMES[$i]}"
  EDITOR_CLI="${EDITOR_BINARIES[$i]}"

  echo "Installing $EXTENSION_ID@$PACKAGE_VERSION into $EDITOR_NAME..."
  if "$EDITOR_CLI" --install-extension "$VSIX_FILE" --force; then
    if report_status "$EDITOR_NAME" "$EDITOR_CLI"; then
      INSTALLED_EDITORS+=("$EDITOR_NAME")
    else
      INSTALL_FAILURES=1
    fi
  else
    echo "  FAIL  $EDITOR_NAME rejected the VSIX installation." >&2
    INSTALL_FAILURES=1
  fi
done

if (( INSTALL_FAILURES )); then
  echo "One or more editor installations could not be verified." >&2
  exit 1
fi

echo ""
echo "Installed $VSIX_FILE successfully."
echo "Reload these editor windows before using the updated extension:"
for editor_name in "${INSTALLED_EDITORS[@]}"; do
  echo "  - $editor_name"
done
