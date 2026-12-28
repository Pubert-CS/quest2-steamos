# Quest 2 device checkpoint

These are development sources for the Hollywood headset running the older SteamOS image. The image build does not install this directory. The service files assume the existing /opt/q2apps installation. The startup helpers target that image's generated launch scripts.

The optics helper expects the driver from commit 336eb3f at image/prebuilt/driver_q2hmd.so. The current branch includes a newer driver. Validate the newer driver on hardware before changing the expected hash. The web helper embeds the dashboard scripts from the earlier build.

Before publishing, test a cold boot, Steam dashboard and Touch shortcuts, capture and playback, recovery after a SteamVR restart, and frame timing in a game on Quest 2. Bare-hand tracking is unavailable. The Hands launcher needs to be checked against the new Headset tab.
