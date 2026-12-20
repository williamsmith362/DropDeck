<img src="Source/boringNotch/Assets.xcassets/logo2.imageset/DropDeck.png" width="88" alt="DropDeck icon">

# DropDeck Preview 3.2

Drop files and links onto your MacBook notch, share them with AirDrop, or sign an IPA for your iPhone. Open Home for music controls, your calendar and battery levels.

![DropDeck shelf with AirDrop and sample files](Source/Shelf.png)

## Run it

Use an Apple silicon Mac with macOS 14 or later, Xcode in Applications and the Command Line Tools. Quit other notch apps first.

Run `./build.command` from this folder. It builds and opens a temporary, ad hoc signed copy. The shelf starts with sample files. Quit from the sparkle menu.

## Sign an IPA

Install the signing and device tools with Homebrew.

```sh
brew install openssl@3 zsign libimobiledevice ideviceinstaller
```

1. Click the signature beside Settings. Choose your P12 and provisioning profile, or an unencrypted ZIP containing both and an optional `password.txt`.
2. Drop in an IPA you can sign. Edit the name, bundle ID, version, build or icon if needed.
3. Click **Sign** to save a new IPA beside the original.
4. Select your iPhone and click **Install**. Use USB or enable Wi-Fi sync in Finder after pairing. Your profile must cover the app and device.

Signing runs locally. Keep certificate ZIPs private. Saving a password to Keychain is optional. Lyrics searches send track and artist names to LRCLIB.

## Credits

Based on [Boring Notch](https://github.com/TheBoredTeam/boring.notch). [GPL 3.0](LICENSE) · [Changes](Source/CHANGES.txt) · [Third-party notices](Source/THIRD_PARTY_LICENSES)

The source includes Swift dependencies and two prebuilt MediaRemoteAdapter binaries for playback.
