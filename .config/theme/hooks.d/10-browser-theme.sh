#!/usr/bin/env bash
# =============================================================================
# Browser Theming Hook (Firefox & Chromium-based browsers)
# =============================================================================
# Synchronizes active theme color scheme and accent styling across browser profiles.
#
# Arguments:
#   $1 - Theme ID      (e.g., "catppuccin-mocha")
#   $2 - Theme Type    ("dark" or "light")
#   $3 - Accent Color  (e.g., "#cba6f7")
#   $4 - Background    (e.g., "#1e1e2e")
# =============================================================================

THEME_ID="${1:-${THEME_ID}}"
THEME_TYPE="${2:-${THEME_TYPE:-dark}}"
THEME_ACCENT="${3:-${THEME_ACCENT}}"
THEME_BG="${4:-${THEME_BG}}"

# Map type to standard color-scheme value (0: default, 1: dark, 2: light)
if [ "${THEME_TYPE}" = "light" ]; then
    PORTAL_SCHEME=2
    PREF_DARK="false"
else
    PORTAL_SCHEME=1
    PREF_DARK="true"
fi

# 1. Update Firefox user.js in all discovered profiles (if existing)
FIREFOX_DIR="${HOME}/.mozilla/firefox"
if [ -d "${FIREFOX_DIR}" ]; then
    for profile in "${FIREFOX_DIR}"/*.default*; do
        if [ -d "${profile}" ]; then
            USER_JS="${profile}/user.js"
            touch "${USER_JS}"
            # Update dark mode preference override
            if grep -q "ui.systemUsesDarkTheme" "${USER_JS}" 2>/dev/null; then
                sed -i "s/user_pref(\"ui.systemUsesDarkTheme\",.*);/user_pref(\"ui.systemUsesDarkTheme\", ${PORTAL_SCHEME});/" "${USER_JS}"
            else
                echo "user_pref(\"ui.systemUsesDarkTheme\", ${PORTAL_SCHEME});" >> "${USER_JS}"
            fi
        fi
    done
fi

# 2. Update Chromium / Chrome / Brave policies or preferences if present
for browser_dir in "${HOME}/.config/chromium" "${HOME}/.config/google-chrome" "${HOME}/.config/BraveSoftware/Brave-Browser"; do
    if [ -d "${browser_dir}" ]; then
        # Ensure dark mode is aligned in Local State if present
        LOCAL_STATE="${browser_dir}/Local State"
        if [ -f "${LOCAL_STATE}" ]; then
            # Sed-friendly flag update without corrupting JSON
            if [ "${THEME_TYPE}" = "dark" ]; then
                sed -i 's/"browser":{"theme":{"color_scheme":2/"browser":{"theme":{"color_scheme":1/g' "${LOCAL_STATE}" 2>/dev/null || true
            else
                sed -i 's/"browser":{"theme":{"color_scheme":1/"browser":{"theme":{"color_scheme":2/g' "${LOCAL_STATE}" 2>/dev/null || true
            fi
        fi
    fi
done
