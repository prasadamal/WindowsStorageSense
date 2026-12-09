# Getting the app to people

Plain-words guide for Amal. Last checked: December 2026. Store rules change, so check the linked pages before you submit.

## 1. Get the installer (.exe) — three ways

**A. Download it from GitHub (easiest, no setup).**
Every push to `claude/content-search` (and to `main`) builds the app on a Windows machine in GitHub.

1. Open the repository on GitHub → **Actions** → the latest green **Build** run.
2. Scroll to **Artifacts** and download **WindowsStorageSense-installer**.
3. Unzip it. Double-click the `Setup` `.exe` inside (named like `WindowsStorageSense Setup 3.1.0.exe`).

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

1. **Pick a new name.** "Windows" and "Storage Sense" are Microsoft names; the Store will likely reject an app called that. Choose your own brand name (for example something under Ariyoo).
2. **Write a privacy policy page** (a simple web page). Say what the app actually does: everything stays on the PC, no data is sent anywhere, the search index can be deleted any time. Store listings need a privacy policy URL.
3. **Add a licence file** to the repository (we don't have one yet).

**Register (free for individuals)**

4. Go to the Microsoft Store developer sign-up (storedeveloper.microsoft.com), sign in with a Microsoft account, choose **Individual**. You verify with a government ID and a selfie. There is no fee for individual developers.
5. In **Partner Center**, create a new app and **reserve the name**.

**Package the app**

6. The Store accepts two kinds of Windows desktop app:
   - **MSIX/AppX package** — the Store signs it for you. **No certificate needed. This is what we use.**
   - **EXE/MSI installer** — must already be signed with a paid certificate from a trusted company, must install silently, and must be hosted at a fixed HTTPS link.
7. Our Windows build already makes a **preview Store package** (artifact `StorageSense-store-package`, a `.appx` file). To make it the real one:
   - In Partner Center open **Product identity**. Copy three values: *Package/Identity/Name*, *Package/Identity/Publisher* (starts with `CN=`), and *Publisher display name*.
   - On GitHub: **Settings → Secrets and variables → Actions → Variables**, add `STORE_IDENTITY_NAME`, `STORE_PUBLISHER`, `STORE_PUBLISHER_NAME` with those values. (They are not secrets.)
   - Run the build again. The new `.appx` matches your Store identity.

**Fill in the listing**

8. Upload the `.appx`. Add description, at least one screenshot, category (Utilities & tools), age rating questionnaire, privacy policy URL.
9. The app needs **"runFullTrust"** (a normal desktop app). Partner Center asks why; answer: *"Desktop app that scans and organises the user's own files and runs a local helper process. No network access."*
10. Submit. Certification usually takes up to about 3 business days. If it fails, the report says why; fix and resubmit.

**Test the Store version before submitting.** Store packages run slightly differently: some writes to the registry and to AppData are redirected into a private copy. Features to check by hand: Startup Manager (startup entries), settings saving, the search index, Organise my PC undo, and the encrypted papers backup (7-Zip). If one misbehaves only in the Store version, tell me and I'll adapt it.

## 4. Code signing (only for the .exe outside the Store)

To remove the SmartScreen warning for the downloadable `.exe`:

- **Microsoft Artifact Signing** (formerly Trusted Signing) — cheapest monthly option, but check whether individuals in India are eligible before paying.
- **A standard (OV) code-signing certificate** from a certificate company — yearly fee, usually on a hardware key or cloud signing service.
- **Free option for open-source projects** — some providers (e.g. SignPath Foundation) sign open-source apps free, if the project qualifies.

Once you have one, tell me and I'll wire it into the build so every installer is signed automatically. Never paste certificate passwords into chat — they go into GitHub secrets.

## 5. winget (Windows' command-line installer)

After a public GitHub Release exists, the app can be added to winget so people can install with `winget install <YourName>.<AppName>`. Microsoft's `wingetcreate` tool makes the submission from the Release link. winget prefers signed installers.

## Order I'd recommend

1. Choose the name → privacy policy page → licence.
2. Register as a Microsoft Store individual developer (free).
3. Reserve the name, put the three identity values into GitHub variables, rebuild, test the `.appx` on a real PC.
4. Submit to the Store.
5. Later: code signing for the website `.exe`, then winget.

## Sources

- Free individual developer registration: https://blogs.windows.com/windowsdeveloper/2025/09/10/free-developer-registration-for-individual-developers-on-microsoft-store/
- Sign up: https://learn.microsoft.com/windows/apps/publish/partner-center/open-a-developer-account
- MSI/EXE submission rules: https://learn.microsoft.com/windows/apps/publish/publish-your-app/msi/app-package-requirements
- MSIX submission: https://learn.microsoft.com/windows/apps/publish/publish-your-app/msix/app-package-requirements
- Code-signing options: https://learn.microsoft.com/windows/apps/package-and-deploy/code-signing-options
- Artifact Signing pricing: https://azure.microsoft.com/pricing/details/artifact-signing/
- electron-builder AppX: https://www.electron.build/appx
