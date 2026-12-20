<img src="Source/boringNotch/Assets.xcassets/logo2.imageset/DropDeck.png" width="88" alt="DropDeck icon">

# DropDeck Preview 3.2

DropDeck turns your MacBook notch into a file shelf, a music player and a place to sign and install iPhone apps.

**[Download DropDeck Preview 3.2 for Mac](https://github.com/williamsmith362/DropDeck/releases/download/v3.2.0-preview/DropDeck-3.2-Mac.zip)** · Apple silicon · macOS 14 or later · 4.29 MB

![DropDeck shelf with AirDrop and sample files](Source/Shelf.png)

## Around the notch

- **Shelf and AirDrop.** Drag files and links to the shelf, then drag them into another app. Right-click a file to preview it with Quick Look, rename it or show it in Finder. Drop files on AirDrop to share them.
- **Music.** Pause, skip tracks or scrub through a song from Home. Customize the controls and show lyrics when available.
- **Calendar and reminders.** See upcoming events and check off reminders without leaving your current app.
- **Batteries.** Click the battery icon to check your Mac, paired iPhone and connected Bluetooth accessories. AirPods can show separate levels for each earbud and the case when macOS reports them.
- **Camera mirror.** Enable the mirror in Settings to check your framing before a video call.
- **Gestures.** Set a hover delay or enable gestures in Settings. Swipe down to open the notch and up to close it.

## Run it

Quit other notch apps, unzip the download and open **DropDeck Preview.app**. Apple has not notarized this ad hoc signed preview, so macOS may block it on first launch. The shelf starts with sample files. Quit from the sparkle menu.

To build from source, install Xcode in Applications and the Command Line Tools, then run `./build.command` from this folder.

## Sign an IPA

For IPA signing and iPhone installation, install Apple’s Command Line Tools and run this Homebrew command.

```sh
brew install openssl@3 zsign libimobiledevice ideviceinstaller
```

1. Click the signature beside Settings. Choose your P12 and provisioning profile, or an unencrypted ZIP containing both and an optional `password.txt`.
2. Drop in an IPA you can sign. Edit the name, bundle ID, version, build or icon if needed.
3. Click **Sign** to save a new IPA beside the original.
4. Select your iPhone and click **Install**. Use USB or enable Wi-Fi sync in Finder after pairing. Your profile must cover the app and device.

Click the phone row to check the connection, iOS version, free storage, battery and profile coverage. If the app is already on your iPhone, DropDeck shows its installed version when available.

Signing runs locally. Keep certificate ZIPs private. Saving a password to Keychain is optional. Lyrics searches send track and artist names to LRCLIB.

## Credits

Based on [Boring Notch](https://github.com/TheBoredTeam/boring.notch). [GPL 3.0](LICENSE) · [Changes](Source/CHANGES.txt) · [Third-party notices](Source/THIRD_PARTY_LICENSES)

The source includes Swift dependencies and two prebuilt MediaRemoteAdapter binaries for playback.
