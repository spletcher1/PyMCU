#!/bin/sh
# Kiosk login session for the MCU (installed by scripts/mcu-config.py as the lightdm session
# pymcu-kiosk). The same as the Pi's /usr/bin/labwc-pi but without -m: labwc then reads only
# ~/.config/labwc, so the system autostart with the desktop (pcmanfm) and taskbar never runs and
# nothing shows before the app but the boot splash image. ~/.config/labwc/autostart starts
# everything the MCU needs. To get the desktop back, set autologin-session=rpd-labwc in
# /etc/lightdm/lightdm.conf.

. /usr/bin/setup_env

if raspi-config nonint is_pi ; then
    export WLR_DRM_FORCE_LIBLIFTOFF=1

    if ! raspi-config nonint gpu_has_mmu ; then
        export WLR_RENDERER=pixman
    fi
fi

exec /usr/bin/labwc "$@"
