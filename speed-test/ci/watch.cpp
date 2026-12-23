// Outside observer: presses a key in any app's window and watches the screen
// for rows to appear. The same stopwatch for every app, whatever it is made of.
//   watch.exe <title part> <enter|f5|none> <x0> <y0> <x1> <y1> [first.bmp]   (fractions of the window)
// Prints {"firstMs":..,"settledMs":..,"pollMs":..} or {"error":".."}.
#define NOMINMAX
#include <windows.h>
#include <dwmapi.h>
#include <shellapi.h>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

static double Now() {
    LARGE_INTEGER f, t; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&t);
    return t.QuadPart * 1000.0 / f.QuadPart;
}
static std::wstring g_part; static HWND g_found;
static BOOL CALLBACK Find(HWND h, LPARAM) {
    wchar_t t[512], c[64]; GetWindowTextW(h, t, 512); GetClassNameW(h, c, 64);
    if (IsWindowVisible(h) && wcscmp(c, L"ConsoleWindowClass") && wcscmp(c, L"CASCADIA_HOSTING_WINDOW_CLASS") && std::wstring(t).find(g_part) != std::wstring::npos) { g_found = h; return FALSE; }
    return TRUE;
}
static void Key(WORD vk) {
    INPUT i[2]{}; i[0].type = i[1].type = INPUT_KEYBOARD; i[0].ki.wVk = i[1].ki.wVk = vk; i[1].ki.dwFlags = KEYEVENTF_KEYUP;
    SendInput(2, i, sizeof(INPUT));
}
static void SaveScreen(HDC screen, const wchar_t* path) {
    const int w = GetSystemMetrics(SM_CXSCREEN), h = GetSystemMetrics(SM_CYSCREEN);
    BITMAPINFO bi{}; bi.bmiHeader = {sizeof(BITMAPINFOHEADER), w, h, 1, 32, BI_RGB, 0, 0, 0, 0, 0};
    void* bits; HDC mem = CreateCompatibleDC(screen);
    SelectObject(mem, CreateDIBSection(screen, &bi, DIB_RGB_COLORS, &bits, nullptr, 0));
    BitBlt(mem, 0, 0, w, h, screen, 0, 0, SRCCOPY); GdiFlush();
    BITMAPFILEHEADER fh{0x4D42, (DWORD)(54 + w * h * 4), 0, 0, 54};
    if (FILE* f = _wfopen(path, L"wb")) { fwrite(&fh, 14, 1, f); fwrite(&bi.bmiHeader, 40, 1, f); fwrite(bits, 4, (size_t)w * h, f); fclose(f); }
}
static int Fail(const char* e) { printf("{\"error\": \"%s\"}\n", e); return 1; }

int wmain(int n, wchar_t** a) {
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (n < 7) return Fail("usage");
    g_part = a[1];
    for (int i = 0; i < 100 && !g_found; i++) { EnumWindows(Find, 0); if (!g_found) Sleep(100); }
    if (!g_found) return Fail("window not found");
    ShowWindow(g_found, SW_RESTORE);
    SetWindowPos(g_found, nullptr, 0, 0, 1024, 720, SWP_NOZORDER);     // the runner's screen is 1024 x 768
    for (int i = 0; i < 20 && GetForegroundWindow() != g_found; i++) {
        Key(VK_MENU);                                                   // lets a background program change focus
        SetForegroundWindow(g_found); Sleep(100);
    }
    const bool front = GetForegroundWindow() == g_found;
    Sleep(800);                                                         // let the resize settle
    RECT r; GetWindowRect(g_found, &r);
    const double W = r.right - r.left, H = r.bottom - r.top;
    const int x = r.left + (int)(W * _wtof(a[3])), y = r.top + (int)(H * _wtof(a[4]));
    const int w = (int)(W * (_wtof(a[5]) - _wtof(a[3]))), h = (int)(H * (_wtof(a[6]) - _wtof(a[4])));
    HDC screen = GetDC(nullptr), mem = CreateCompatibleDC(screen);
    BITMAPINFO bi{}; bi.bmiHeader = {sizeof(BITMAPINFOHEADER), w, -h, 1, 32, BI_RGB, 0, 0, 0, 0, 0};
    void* bits; SelectObject(mem, CreateDIBSection(screen, &bi, DIB_RGB_COLORS, &bits, nullptr, 0));
    std::vector<unsigned> base(w * h), last(w * h), cur(w * h);
    auto grab = [&](std::vector<unsigned>& v) { BitBlt(mem, 0, 0, w, h, screen, x, y, SRCCOPY); GdiFlush(); memcpy(v.data(), bits, v.size() * 4); };
    auto differ = [&](const std::vector<unsigned>& p, const std::vector<unsigned>& q) {
        int c = 0;
        for (size_t i = 0; i < p.size(); i++)
            for (int s = 0; s < 24; s += 8) if (abs((int)(p[i] >> s & 255) - (int)(q[i] >> s & 255)) > 24) { c++; break; }
        return c;
    };
    if (!wcscmp(a[2], L"none")) { printf("{\"front\": %s}\n", front ? "true" : "false"); return 0; }
    grab(base);
    int blank = 0; for (auto p : base) blank += p == base[0];
    Sleep(400); grab(last);
    if (differ(base, last) > 20) return Fail("the watched area was still changing before the key press");
    const double t0 = Now();
    Key(!wcscmp(a[2], L"f5") ? VK_F5 : VK_RETURN);
    double first = -1, changed = 0; int polls = 0;
    last = base;
    for (;;) {
        grab(cur); const double t = Now() - t0; polls++;
        if (first < 0 && differ(base, cur) > (int)cur.size() / 200) { first = t; if (n > 7) SaveScreen(screen, a[7]); }
        if (differ(last, cur) > 20) { changed = t; last = cur; }
        if (first >= 0 && t - changed > 9000) break;
        if (t > 90000) return Fail(first < 0 ? "no rows in 90 seconds" : "never settled");
        Sleep(1);
    }
    printf("{\"firstMs\": %.1f, \"settledMs\": %.1f, \"pollMs\": %.1f, \"blankBefore\": %.2f, \"front\": %s}\n", first, changed, (Now() - t0) / polls, blank / (double)base.size(), front ? "true" : "false");
    return 0;
}
