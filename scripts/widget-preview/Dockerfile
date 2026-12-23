# Plasma 6 without a screen, for scripts/widget-preview.sh.
FROM ubuntu:26.04
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        dbus-daemon \
        fonts-dejavu-core \
        imagemagick \
        kde-style-breeze \
        kf6-breeze-icon-theme \
        kpackagetool6 \
        libgl1-mesa-dri \
        plasma-desktoptheme \
        plasma-sdk \
        python3 \
        qml6-module-org-kde-desktop \
        qml6-module-org-kde-kquickcontrols \
        qml6-module-org-kde-plasma-plasma5support \
        qt6-svg-plugins \
        xauth \
        xdotool \
        xvfb \
    && rm -rf /var/lib/apt/lists/*
ENV LANG=C.UTF-8
