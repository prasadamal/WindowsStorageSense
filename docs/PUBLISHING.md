# Getting the app to people

Plain-words guide for Amal. Last checked: December 2026. Store rules change, so check the linked pages before you submit.

## 1. Get the installer (.exe) — three ways

**A. Download it from GitHub (easiest, no setup).**
Every push to `claude/content-search` (and to `main`) builds the app on a Windows machine in GitHub.

1. Open the repository on GitHub → **Actions** → the latest green **Build** run.
2. Scroll to **Artifacts** and download **Adukku-installer**.
3. Unzip it. Double-click the `Setup` `.exe` inside (named like `Adukku-Setup-3.1.0.exe`).

**B. Build it on your own Windows PC.**
Install Python 3.11, Node 20 and Git. Then in PowerShell, inside the project folder:

```powershell
.\scripts\build-win.ps1
```

The installer appears in `frontend\dist-electron\`.

**C. Make a public release.**
Push a version tag (for example `v3.1.0`). GitHub builds the installer and attaches it to a **Release** page that anyone can download from. Only do this when you are happy with the build — a tag is public.

### Why Windows warns "Windows protected your PC"

The installer is not signed yet. Windows SmartScreen shows a blue warning for unsigned apps from unknown publishers. People can click **More info → Run anyway**, but many won't. The fix is either the Microsoft Store (the Store signs it for you) or a code-signing certificate (section 4).

## 2. Play Store and App Store? Not for this app

- **Google Play Store** is for Android phones. (Forward, the phone app, goes there.)
- **Apple App Store** is for iPhone/iPad/Mac.
- This app is a **Windows** app. Its stores are: **Microsoft Store**, **winget** (Windows' built-in app installer), and your own **GitHub Releases / website**.

## 3. Microsoft Store — step by step

**Before you start**

1. **Name: Adukku** (chosen December 2026). Before submitting, check it is free: reserve it in Partner Center, search the trademark register at ipindia.gov.in, and check the .com/.in address.
2. **Write a privacy policy page** (a simple web page). Say what the app actually does: everything stays on the PC, no data is sent anywhere, the search index can be deleted any time. Store listings need a privacy policy URL.
3. **Add a licence file** to the repository (we don't have one yet).

**Register (free for individuals)**

4. Go to the Microsoft Store developer sign-up (storedeveloper.microsoft.com), sign in with a Microsoft account, choose **Individual**. You verify with a government ID and a selfie. There is no fee for individual developers.
5. In **Partner Center**, create a new app and **reserve the name**.

**Package the app**

6. The Store accepts two kinds of Windows desktop app:
   - **MSIX/AppX package** — the Store signs it for you. **No certificate needed. This is what we use.**
   - **EXE/MSI installer** — must already be signed with a paid certificate from a trusted company, must install silently, and must be hosted at a fixed HTTPS link.
7. Our Windows build already makes a **preview Store package** (artifact `Adukku-store-package`, a `.appx` file). To make it the real one:
   - In Partner Center open **Product identity**. Copy three values: *Package/Identity/Name*, *Package/Identity/Publisher* (starts with `CN=`), and *Publisher display name*.
   - On GitHub: **Settings → Secrets and variables → Actions → Variables**, add `STORE_IDENTITY_NAME`, `STORE_PUBLISHER`, `STORE_PUBLISHER_NAME` with those values. (They are not secrets.)
   - Run the build again. The new `.appx` matches your Store identity.

**Fill in the listing**

8. Upload the `.appx`. Add description, at least one screenshot, category (Utilities & tools), age rating questionnaire, privacy policy URL.
9. The app needs **"runFullTrust"** (a normal desktop app). Partner Center asks why; answer: *"Desktop app that scans and organises the user's own files and runs a local helper process. It only connects to the internet when the user shares a file."* (The Store version doesn't check for updates itself, because the Store updates it.)
10. Submit. Certification usually takes up to about 3 business days. If it fails, the report says why; fix and resubmit.

**Test the Store version before submitting.** Store packages run slightly differently: some writes to the registry and to AppData are redirected into a private copy. Features to check by hand: Startup Manager (startup entries), settings saving, the search index, Organise my PC undo, and the encrypted papers backup (7-Zip). If one misbehaves only in the Store version, tell me and I'll adapt it.

## 4. Code signing (only for the .exe outside the Store)

To remove the SmartScreen warning for the downloadable `.exe`:

- **Microsoft Artifact Signing** (formerly Trusted Signing) — cheapest monthly option, but check whether individuals in India are eligible before paying.
- **A standard (OV) code-signing certificate** from a certificate company — yearly fee, usually on a hardware key or cloud signing service.
- **Free option for open-source projects** — some providers (e.g. SignPath Foundation) sign open-source apps free, if the project qualifies.

**The build is already wired for a certificate file (.pfx).** When you have one:

1. On your PC, turn the .pfx into text: in PowerShell, `[Convert]::ToBase64String([IO.File]::ReadAllBytes("C:\path\cert.pfx")) | Set-Clipboard`
2. On GitHub: **Settings → Secrets and variables → Actions → New repository secret**:
   - `WIN_CSC_LINK`: paste the text from step 1.
   - `WIN_CSC_KEY_PASSWORD`: the certificate's password.
3. Run the build again. Every installer is now signed. Never paste certificates or passwords into chat.

If the certificate only works through a cloud signing service or a USB key (most new certificates), or you choose Microsoft Artifact Signing, tell me which one. Each needs a slightly different build step.

## 4b. Automatic updates: how to release a new version

The app checks this repository's **GitHub Releases** once a day and updates itself. To publish an update:

1. Change `"version"` in `frontend/package.json` (for example 3.1.0 → 3.2.0) and merge to `main`.
2. Create a tag with the same number, starting with `v` (for example `v3.2.0`). GitHub builds the installer and creates the Release with three files: the installer, its `.blockmap`, and `latest.yml`.
3. Within a day, every installed copy downloads it in the background and shows **"Adukku 3.2.0 is ready · Restart now"**.

Notes:
- The repository must stay **public**, or installed copies cannot see the Releases.
- Don't delete `latest.yml` from a Release; it's what the app reads.
- A release marked "pre-release" (tags with `-beta` or `-rc`) is not offered to users.
- Once signing is on, keep using the same certificate (or the same publisher name). Updates check that the new installer comes from the same publisher.

## 5. winget (Windows' command-line installer)

After a public GitHub Release exists, the app can be added to winget so people can install with `winget install <YourName>.<AppName>`. Microsoft's `wingetcreate` tool makes the submission from the Release link. winget prefers signed installers.

## App identity (decided December 2026, don't change after release)

These names are hidden from users but tie installs, updates and settings
together. Changing any of them after the first public release breaks upgrades:

| What | Value | Note |
|---|---|---|
| Name people see | **Adukku** | window, Start menu, installer, Store listing |
| Installer app ID (`appId` in `frontend/package.json`) | `com.windowsstoragesense.app` | kept from before the rename, so existing test installs upgrade in place |
| Data folders | `%LOCALAPPDATA%\WindowsStorageSense`, `%APPDATA%\WindowsStorageSense` | kept so settings, search index and Undo history survive |
| Store identity | from Partner Center (repository variables) | reserve "Adukku" first; until then the Store build uses a placeholder |

The Store identity and code signing need your Microsoft account and a
certificate (sections 3 and 4); the build picks them up automatically once they
are added.

## Order I'd recommend

1. Choose the name → privacy policy page → licence.
2. Register as a Microsoft Store individual developer (free).
3. Reserve the name, put the three identity values into GitHub variables, rebuild, test the `.appx` on a real PC.
4. Submit to the Store.
5. Later: code signing for the website `.exe`, then winget.
6. Every new version: bump the version, tag it (section 4b).

## Sources

- Free individual developer registration: https://blogs.windows.com/windowsdeveloper/2025/09/10/free-developer-registration-for-individual-developers-on-microsoft-store/
- Sign up: https://learn.microsoft.com/windows/apps/publish/partner-center/open-a-developer-account
- MSI/EXE submission rules: https://learn.microsoft.com/windows/apps/publish/publish-your-app/msi/app-package-requirements
- MSIX submission: https://learn.microsoft.com/windows/apps/publish/publish-your-app/msix/app-package-requirements
- Code-signing options: https://learn.microsoft.com/windows/apps/package-and-deploy/code-signing-options
- Artifact Signing pricing: https://azure.microsoft.com/pricing/details/artifact-signing/
- electron-builder AppX: https://www.electron.build/appx
- Auto update: https://www.electron.build/auto-update
