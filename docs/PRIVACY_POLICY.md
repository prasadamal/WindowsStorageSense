# Adukku privacy policy

*Draft, December 2026. Publish it at a public web address before the first
public release (the Microsoft Store asks for that address). Replace the
contact line with a monitored address.*

Adukku is a Windows app that helps you find, tidy and protect the files on
your own PC. It is built to work **without sending your data anywhere**.

## What stays on your PC

Everything Adukku learns about your files stays on your computer:

- the list of your drives, folders and files, and their sizes and dates;
- the search index for "Search inside files" (words, a small on-device AI
  model's summary of meaning, text read from photos of documents);
- reminders and dates found in your documents ("Coming up");
- settings, the history of Organise runs (for Undo), and logs.

They live in `%LOCALAPPDATA%\WindowsStorageSense` and
`%APPDATA%\WindowsStorageSense` (the folders keep the app's earlier name).
Delete them, or uninstall Adukku, and they are gone. The search index can be
deleted any time from the search page.

Adukku never reads protected places: Windows and program folders, app data,
browser profiles, password-manager files, keys and other secret files. Folders
you mark **Private** are never indexed or previewed.

Adukku has no accounts, no ads, no analytics and no tracking. Nothing about
you or your files is sent to us. We do not have a server that receives it.

## The only times Adukku connects to the internet

1. **Update check** (on by default; Settings → Updates to turn it off). Once a
   day Adukku asks this project's GitHub Releases page whether a new version
   exists and, if so, downloads it. GitHub sees a normal download request (your
   IP address and the app's version), the same as any visit to the website. No
   information about your files is sent. The Microsoft Store version leaves
   updates to the Store.
2. **Internet Transfer**, only when you use it: the one file you pick is
   uploaded to **file.io**, a file-sharing service run by another company, to
   create a download link. file.io's own privacy policy applies to that file.
   Anyone with the link can download it until it expires or is downloaded.
   Wi-Fi transfer, by contrast, sends files directly between your devices on
   your own network.

## Children

Adukku does not collect personal information from anyone, including children.

## Changes

If this policy changes, the new version will be published at the same address
with a new date, and a release note will say what changed.

## Contact

Questions: support@ariyoo.app (replace with the address you monitor).
