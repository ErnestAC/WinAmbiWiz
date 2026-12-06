# AmbiWiz for Windows

AmbiWiz is a small Python application that makes WiZ smart lights react to the colors displayed on a Windows desktop.

The lights are treated as a single illumination zone. Every configured WiZ light receives the exact same RGB value.

## Features

- Windows desktop capture using DXGI Desktop Duplication through `dxcam`
- One shared ambient color
- Multiple WiZ lights can be controlled together
- Same RGB value sent to every light
- Saturation enhancement
- Brightness enhancement
- Contrast enhancement
- Smooth color transitions
- Dark-pixel filtering
- Black-screen detection
- Configurable sampling density
- UDP communication directly with WiZ lights
- Automatic recovery when fullscreen apps freeze the capture, with a low-resolution fallback capture
- No WSL, PipeWire, D-Bus, GNOME or GStreamer required

> **Note:** AmbiWiz cannot react to DRM-protected video such as Netflix, Hulu, Disney+, Prime Video or Max. See [Limitations](#limitations).

## Requirements

- Windows 10 or Windows 11
- Python 3.10 or newer
- WiZ lights reachable on the local network
- WiZ lights with their IP addresses configured in `ambiwiz.py`

## Installation

Open Command Prompt in the AmbiWiz directory and run:

    install.bat

Or install the dependencies manually:

    python -m pip install --upgrade "dxcam[winrt]" numpy

## Configuration

Open:

    ambiwiz.py

The WiZ lights are configured near the top of the file:

    WIZ_LIGHTS = [
        "10.0.0.153",
        "10.0.0.50",
    ]

Replace those addresses with the IP addresses of the lights you want AmbiWiz to control.

The lights are intentionally treated as one zone. They do not have separate left/right colors.

### Color response

These values control how noticeable and responsive the lighting is:

    UPDATE_INTERVAL = 0.05
    SMOOTHING = 0.25

    SATURATION_BOOST = 1.60
    BRIGHTNESS_BOOST = 1.35
    MIN_BRIGHTNESS = 0.08
    CONTRAST = 1.20

    COLOR_THRESHOLD = 2
    DARK_THRESHOLD = 10
    BLACK_SCREEN_THRESHOLD = 8

### Monitor selection

The initial Windows version captures one DXGI monitor output at a time.

The default is:

    CAPTURE_MONITOR = 0

Use `1`, `2`, etc. to select another display exposed by DXGI.

A later version can combine multiple monitor outputs into one shared color if desired.

### Screen sampling

The screen is sampled rather than processing every pixel:

    SAMPLE_COLUMNS = 32
    SAMPLE_ROWS = 18

Increasing these values analyzes more pixels but uses more CPU.

### Fullscreen apps

Some fullscreen games and apps cause Desktop Duplication to stop delivering new frames, which would otherwise freeze the lights on the last desktop color. AmbiWiz detects this and switches to a low-resolution GDI capture until the main capture works again:

    CAPTURE_BACKEND = "dxgi"            # or "winrt" (Windows Graphics Capture)
    STALE_FRAME_TIMEOUT = 2.0           # seconds without new frames before falling back
    GDI_FALLBACK = True                 # low-res GDI screen capture
    PRINTWINDOW_FALLBACK = True         # ask the fullscreen window to render itself if GDI sees black
    MAIN_CAPTURE_RETRY_INTERVAL = 10.0  # how often to retry the main capture
    AUTO_FALLBACK_AFTER = 3             # switch dxgi -> winrt after this many failed retries

The `winrt` backend requires the `dxcam[winrt]` extras, which `install.bat` installs.

If a game still produces no lighting, switch it from exclusive fullscreen to borderless or windowed fullscreen in its settings.

## Running

Run:

    python ambiwiz.py

You should see something similar to:

    ==========================================
     AmbiWiz - Windows
    ==========================================

    Illumination zone:
      -> 10.0.0.153
      -> 10.0.0.50

    Both lights will always receive the same RGB value.

    Capture: Windows Desktop Duplication

    AmbiWiz is running.
    Mode: Single illumination zone
    Lights: 2

Stop with:

    Ctrl+C

## Network

AmbiWiz sends WiZ UDP commands directly to each configured light.

The default WiZ control port is:

    38899

The computer and WiZ lights must be able to communicate with each other over the local network.

If the lights do not react, check:

1. The IP addresses in `WIZ_LIGHTS`.
2. That the lights are powered on.
3. That the Windows PC can reach the lights.
4. That UDP traffic to port 38899 is not being blocked.

## Screen capture

The Windows version uses DXGI Desktop Duplication through `dxcam`.

This avoids the GNOME ScreenCast / PipeWire / D-Bus system used by the Linux version.

The capture runs continuously in memory and AmbiWiz only keeps the most recent frame for color analysis.

## Important monitor note

The initial Windows version captures one DXGI monitor output at a time.

The default is:

    CAPTURE_MONITOR = 0

If you have multiple monitors, set this to the desired DXGI output index.

If you want the Windows version to combine all monitors into one shared color, that can be added without changing the WiZ/color-processing portion of the program.

## Limitations

### DRM-protected streaming video does not work

AmbiWiz **does not work with DRM-protected video on Windows.** While protected video is playing, AmbiWiz sees a black screen and turns the lights off. This happens in every browser (Firefox, Chrome, Edge) and in the services' own Windows apps.

#### Services that will not work

These services protect their video with Google's **Widevine** DRM in browsers. Edge and the Windows apps may use Microsoft's PlayReady instead, with the same result.

| Service | Notes |
| --- | --- |
| Netflix | |
| Hulu | |
| Disney+ | |
| Amazon Prime Video | Including Freevee and channel subscriptions |
| Max (HBO Max) | |
| Apple TV+ | On the web (tv.apple.com) |
| Paramount+ | |
| Peacock | |
| Crunchyroll | |
| ESPN+ | |
| DAZN | |
| Starz | |
| MGM+ | |
| Discovery+ | |
| Sling TV, Fubo, Philo, YouTube TV | Live TV services |
| YouTube | **Only** purchased/rented movies and TV shows and YouTube Primetime Channels. Regular YouTube videos work. |
| Google TV / Google Play Movies, Fandango at Home (Vudu) | Purchased or rented movies |

This list is not complete. Any service that requires Firefox's "Play DRM-controlled content" setting to be enabled is protected with Widevine and will not work.

#### Why it does not work

1. **The video is encrypted.** The streaming service sends the video encrypted. Only the Widevine module that runs inside the browser can decrypt it, and it does so only after the service's license server has approved the playback.
2. **The service sets the rules.** The license that comes with each video states how it must be protected, for example that it must not be screen-captured. Widevine, the graphics driver and Windows enforce those rules. The user and AmbiWiz cannot change them.
3. **Windows blacks out every capture.** The decrypted frames are placed in protected graphics memory, or in a window marked as protected. Windows shows them on the monitor, but substitutes black for the protected area in any screen capture. That includes Desktop Duplication, Windows Graphics Capture, GDI, PrintWindow, screenshots and recording software such as OBS.

AmbiWiz can only analyze what Windows' capture interfaces give it, and for protected video that is a black image. The protection is working as designed, and AmbiWiz does not attempt to bypass it.

#### How to tell if a video is protected

Take a screenshot (Win+Shift+S) while it is playing. If the video area is black in the screenshot, the video is DRM-protected and AmbiWiz cannot react to it.

#### What still works

Unprotected content works normally, for example games, regular YouTube videos, local video files, Twitch, photos and the desktop.

## Troubleshooting

### Lights turn off while streaming video

The video is DRM-protected. See [Limitations](#limitations).

### Lights freeze in fullscreen games

See [Fullscreen apps](#fullscreen-apps).

### `dxcam` cannot be installed

Make sure you are using a supported 64-bit Windows Python installation.

Then try:

    python -m pip install --upgrade pip
    python -m pip install "dxcam[winrt]" numpy

### Python is not recognized

Install Python and enable the option to add Python to PATH.

Then open a new Command Prompt.

### Lights do not respond

Verify the IP addresses and test network connectivity.

For example:

    ping 10.0.0.153
    ping 10.0.0.50

Ping availability does not guarantee that UDP port 38899 is permitted, but it is a useful first network check.

### Colors are too weak

Increase:

    SATURATION_BOOST
    BRIGHTNESS_BOOST

You can also increase:

    CONTRAST

### Colors change too slowly

Increase:

    SMOOTHING

For example:

    SMOOTHING = 0.35

Higher values make the lights follow the screen more aggressively.

### Colors change too quickly

Decrease:

    SMOOTHING

For example:

    SMOOTHING = 0.15

## Project structure

    AmbiWiz/
    ├── ambiwiz.py
    ├── install.bat
    └── README.md

## License

Use and modify the project as needed for your own AmbiWiz setup.
