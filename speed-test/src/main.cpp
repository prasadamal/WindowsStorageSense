// File list speed test: one plain Windows window that lists a big folder.
//
// The rule this app exists to test: the window never waits for the disk.
// A reader thread lists the folder and posts rows; the window thread only
// draws. Drawing is Direct2D/DirectWrite on a flip-model swap chain, and only
// the rows on screen are ever laid out.
#include "core.h"
#include <windowsx.h>
#include <commctrl.h>
#include <d2d1_1.h>
#include <d3d11.h>
#include <dwmapi.h>
#include <dwrite.h>
#include <dxgi1_3.h>
#include <shellapi.h>
#include <shlobj.h>
#include <timeapi.h>
#include <wrl/client.h>
#include <algorithm>
#include <cmath>
#include <iterator>
#include <thread>
using Microsoft::WRL::ComPtr;

// ---- settings -------------------------------------------------------------
constexpr float  kRowH = 28, kHeadH = 30, kBarW = 14;      // in 1/96 inch
constexpr double kSteadySpeed = 10000;                     // px (1/96") per second
constexpr double kSteadyMs = 6000, kSweepMs = 5000;
constexpr UINT WM_BATCH = WM_APP + 1, WM_JOBDONE = WM_APP + 2;
enum { IDC_MAKE = 100, IDC_RUN, IDC_OPEN, IDC_OTHER, IDC_SHOW, IDC_COPY, IDC_REMOVE, IDC_STATUS, IDC_RESULTS, IDT_PROGRESS = 1 };

struct Options {
    bool automatic = false;
    int runs = 5;
    int count = kTestFiles;
    bool scroll = true;
    std::wstring folder, json;
} g_opt;

// ---- state ----------------------------------------------------------------
HWND g_main, g_list, g_status, g_results;
HWND g_buttons[7];
HFONT g_font, g_mono;
TestPlace g_place;
double g_startMs = -1;                                     // process start -> first frame

std::atomic<uint32_t> g_generation{0};
std::vector<Row> g_rows;
std::vector<Arena> g_arenas;
std::wstring g_path;
bool g_loading = false;
double g_scroll = 0, g_target = 0;                         // top edge, 1/96"
bool g_dirty = true;
int g_hover = -1;
bool g_dragBar = false; double g_dragOffset = 0;

struct OpenTiming { double start = 0, first = -1, full = -1, read = 0, sort = 0, busy = 0; size_t rows = 0; };
struct ScrollTiming {
    const char* name; std::vector<double> gaps, work; double refresh = 16.667;
    int shown = 0, missed = 0; double worst = 0, p99 = 0, meanWork = 0, maxWork = 0;
};
OpenTiming g_open;
bool g_waitFirst = false, g_waitFull = false;
std::vector<OpenTiming> g_opens;
std::vector<ScrollTiming> g_scrolls;

enum class Step { Idle, Opening, PauseAfterOpen, Steady, PauseAfterSteady, Sweep };
Step g_step = Step::Idle;
int g_runsLeft = 0;
double g_stepAt = 0, g_lastPresent = 0;

Progress* g_job = nullptr;                                 // making or removing files
bool g_jobIsMake = false;
double g_jobStart = 0;

// ---- drawing --------------------------------------------------------------
struct Gpu {
    ComPtr<ID3D11Device> d3d;
    ComPtr<IDXGISwapChain2> chain;
    ComPtr<ID2D1Factory1> d2d;
    ComPtr<ID2D1Device> dev;
    ComPtr<ID2D1DeviceContext> ctx;
    ComPtr<ID2D1Bitmap1> target;
    ComPtr<ID2D1SolidColorBrush> brush;
    ComPtr<IDWriteFactory> dw;
    ComPtr<IDWriteTextFormat> text, minor, right;
    HANDLE wait = nullptr;
    std::wstring adapter;
    bool software = false;
    float scale = 1, w = 0, h = 0;
} g;

struct Slot { int64_t row = -1; float nameW = 0; ComPtr<IDWriteTextLayout> cell[4]; };
Slot g_slots[512];
void ForgetText() { for (auto& s : g_slots) s.row = -1; }

#define TRY(x) do { HRESULT hr_ = (x); if (FAILED(hr_)) return hr_; } while (0)

HRESULT MakeTarget() {
    g.ctx->SetTarget(nullptr);
    g.target.Reset();
    ComPtr<IDXGISurface> surface;
    TRY(g.chain->GetBuffer(0, IID_PPV_ARGS(&surface)));
    D2D1_BITMAP_PROPERTIES1 bp{};
    bp.pixelFormat = {DXGI_FORMAT_B8G8R8A8_UNORM, D2D1_ALPHA_MODE_IGNORE};
    bp.dpiX = bp.dpiY = 96 * g.scale;
    bp.bitmapOptions = D2D1_BITMAP_OPTIONS_TARGET | D2D1_BITMAP_OPTIONS_CANNOT_DRAW;
    TRY(g.ctx->CreateBitmapFromDxgiSurface(surface.Get(), &bp, &g.target));
    g.ctx->SetTarget(g.target.Get());
    g.ctx->SetDpi(96 * g.scale, 96 * g.scale);
    return S_OK;
}

HRESULT MakeGpu() {
    if (g.wait) CloseHandle(g.wait);
    auto d2d = g.d2d; auto dw = g.dw;
    g = Gpu{}; g.d2d = d2d; g.dw = dw;
    ForgetText();
    const UINT flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT;
    if (FAILED(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, flags, nullptr, 0, D3D11_SDK_VERSION, &g.d3d, nullptr, nullptr)))
        TRY(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_WARP, nullptr, flags, nullptr, 0, D3D11_SDK_VERSION, &g.d3d, nullptr, nullptr));
    ComPtr<IDXGIDevice1> dxgi; TRY(g.d3d.As(&dxgi));
    ComPtr<IDXGIAdapter> adapter; TRY(dxgi->GetAdapter(&adapter));
    DXGI_ADAPTER_DESC ad{}; adapter->GetDesc(&ad);
    g.adapter = ad.Description;
    g.software = ad.VendorId == 0x1414;                    // Microsoft Basic Render Driver
    ComPtr<IDXGIFactory2> factory; TRY(adapter->GetParent(IID_PPV_ARGS(&factory)));

    RECT r; GetClientRect(g_list, &r);
    DXGI_SWAP_CHAIN_DESC1 sd{};
    sd.Width = std::max(1L, r.right); sd.Height = std::max(1L, r.bottom);
    sd.Format = DXGI_FORMAT_B8G8R8A8_UNORM; sd.SampleDesc.Count = 1;
    sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT; sd.BufferCount = 2;
    sd.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD; sd.AlphaMode = DXGI_ALPHA_MODE_IGNORE;
    sd.Flags = DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT;
    ComPtr<IDXGISwapChain1> chain;
    TRY(factory->CreateSwapChainForHwnd(g.d3d.Get(), g_list, &sd, nullptr, nullptr, &chain));
    TRY(chain.As(&g.chain));
    factory->MakeWindowAssociation(g_list, DXGI_MWA_NO_ALT_ENTER);
    g.chain->SetMaximumFrameLatency(2);                    // one frame in hand, as browsers keep
    g.wait = g.chain->GetFrameLatencyWaitableObject();

    if (!g.d2d) {
        D2D1_FACTORY_OPTIONS fo{};
        TRY(D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, __uuidof(ID2D1Factory1), &fo, (void**)g.d2d.GetAddressOf()));
    }
    TRY(g.d2d->CreateDevice(dxgi.Get(), &g.dev));
    TRY(g.dev->CreateDeviceContext(D2D1_DEVICE_CONTEXT_OPTIONS_NONE, &g.ctx));
    TRY(g.ctx->CreateSolidColorBrush(D2D1::ColorF(0, 0, 0), &g.brush));
    if (!g.dw) TRY(DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED, __uuidof(IDWriteFactory), (IUnknown**)g.dw.GetAddressOf()));
    auto format = [](float size, DWRITE_TEXT_ALIGNMENT align, ComPtr<IDWriteTextFormat>& f) -> HRESULT {
        TRY(g.dw->CreateTextFormat(L"Segoe UI", nullptr, DWRITE_FONT_WEIGHT_NORMAL, DWRITE_FONT_STYLE_NORMAL,
                                   DWRITE_FONT_STRETCH_NORMAL, size, L"", &f));
        f->SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP);
        f->SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_CENTER);
        f->SetTextAlignment(align);
        DWRITE_TRIMMING t{DWRITE_TRIMMING_GRANULARITY_CHARACTER, 0, 0};
        ComPtr<IDWriteInlineObject> dots;
        if (SUCCEEDED(g.dw->CreateEllipsisTrimmingSign(f.Get(), &dots))) f->SetTrimming(&t, dots.Get());
        return S_OK;
    };
    TRY(format(14, DWRITE_TEXT_ALIGNMENT_LEADING, g.text));
    TRY(format(12, DWRITE_TEXT_ALIGNMENT_LEADING, g.minor));
    TRY(format(12, DWRITE_TEXT_ALIGNMENT_TRAILING, g.right));
    g.scale = GetDpiForWindow(g_list) / 96.0f;
    g.w = r.right / g.scale; g.h = r.bottom / g.scale;
    return MakeTarget();
}

void ResizeGpu() {
    if (!g.chain) return;
    RECT r; GetClientRect(g_list, &r);
    if (r.right <= 0 || r.bottom <= 0) return;
    g.ctx->SetTarget(nullptr);
    g.target.Reset();
    g.scale = GetDpiForWindow(g_list) / 96.0f;
    g.w = r.right / g.scale; g.h = r.bottom / g.scale;
    HRESULT hr = g.chain->ResizeBuffers(0, r.right, r.bottom, DXGI_FORMAT_UNKNOWN, DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT);
    if (FAILED(hr) || FAILED(MakeTarget())) MakeGpu();
    ForgetText();
    g_dirty = true;
}

double ViewH() { return std::max(0.0f, g.h - kHeadH); }
double MaxScroll() { return std::max(0.0, g_rows.size() * (double)kRowH - ViewH()); }

struct Columns { float name, modified, type, size, end; };
Columns Cols() {
    Columns c; c.end = g.w - kBarW - 8;
    c.size = c.end - 80; c.type = c.size - 90; c.modified = c.type - 140; c.name = 40;
    return c;
}

std::wstring SizeText(const Row& r) {
    if (r.IsDir()) return L"";
    wchar_t t[32]; double v = (double)r.size;
    if (v < 1024) swprintf(t, 32, L"%llu B", (unsigned long long)r.size);
    else {
        const wchar_t* u[] = {L"KB", L"MB", L"GB", L"TB"}; int i = 0;
        for (v /= 1024; v >= 1024 && i < 3; i++) v /= 1024;
        swprintf(t, 32, L"%.1f %ls", v, u[i]);
    }
    return t;
}
std::wstring DateText(int64_t ft) {
    FILETIME f{(DWORD)ft, (DWORD)(ft >> 32)}, l; SYSTEMTIME s;
    wchar_t d[64] = L"", t[64] = L"";
    if (!FileTimeToLocalFileTime(&f, &l) || !FileTimeToSystemTime(&l, &s)) return L"";
    GetDateFormatEx(LOCALE_NAME_USER_DEFAULT, DATE_SHORTDATE, &s, nullptr, d, 64, nullptr);
    GetTimeFormatEx(LOCALE_NAME_USER_DEFAULT, TIME_NOSECONDS, &s, nullptr, t, 64);
    return std::wstring(d) + L" " + t;
}
std::wstring TypeText(const Row& r) {
    if (r.IsDir()) return L"Folder";
    for (uint32_t i = r.len; i-- > 1;)
        if (r.name[i] == L'.') { std::wstring e(r.name + i + 1, r.len - i - 1); CharUpperBuffW(e.data(), (DWORD)e.size()); return e; }
    return L"File";
}

Slot& TextFor(int64_t i, const Columns& c) {
    Slot& s = g_slots[i % std::size(g_slots)];
    if (s.row == i) return s;
    const Row& r = g_rows[(size_t)i];
    auto make = [](const wchar_t* t, UINT32 n, IDWriteTextFormat* f, float w, ComPtr<IDWriteTextLayout>& out) {
        out.Reset();
        g.dw->CreateTextLayout(t, n, f, std::max(1.0f, w), kRowH, &out);
    };
    const auto date = DateText(r.modified), type = TypeText(r), size = SizeText(r);
    make(r.name, r.len, g.text.Get(), c.modified - c.name - 12, s.cell[0]);
    make(date.data(), (UINT32)date.size(), g.minor.Get(), c.type - c.modified - 8, s.cell[1]);
    make(type.data(), (UINT32)type.size(), g.minor.Get(), c.size - c.type - 8, s.cell[2]);
    make(size.data(), (UINT32)size.size(), g.right.Get(), c.end - c.size, s.cell[3]);
    s.row = i;
    return s;
}

void Fill(float l, float t, float r, float b, UINT32 rgb, float a = 1) {
    g.brush->SetColor(D2D1::ColorF(rgb, a));
    g.ctx->FillRectangle(D2D1::RectF(l, t, r, b), g.brush.Get());
}

void BarThumb(double& top, double& height) {               // inside the list area
    const double view = ViewH(), total = std::max(view, g_rows.size() * (double)kRowH);
    height = std::max(32.0, view * view / std::max(1.0, total));
    top = MaxScroll() > 0 ? (view - height) * (g_scroll / MaxScroll()) : 0;
}

HRESULT Draw() {
    auto* x = g.ctx.Get();
    const Columns c = Cols();
    x->BeginDraw();
    x->SetTransform(D2D1::Matrix3x2F::Identity());
    x->Clear(D2D1::ColorF(0xFFFFFF));
    const double top = std::round(g_scroll * g.scale) / g.scale;     // whole pixels: crisp text
    const int64_t n = (int64_t)g_rows.size();
    const int64_t first = (int64_t)(top / kRowH);
    for (int64_t i = first; i < n; i++) {
        const float y = (float)(kHeadH + i * (double)kRowH - top);
        if (y >= g.h) break;
        if (i == g_hover) Fill(0, y, c.end + 8, y + kRowH, 0xE8F0FE);
        Slot& s = TextFor(i, c);
        const Row& r = g_rows[(size_t)i];
        if (r.IsDir()) { Fill(14, y + 8, 21, y + 11, 0xE0A63A); Fill(14, y + 10, 30, y + 21, 0xF2BE54); }
        else { Fill(16, y + 6, 28, y + 22, 0x9AA7B8); Fill(17, y + 7, 27, y + 21, 0xF6F8FB); Fill(19, y + 11, 25, y + 12, 0x9AA7B8); Fill(19, y + 14, 25, y + 15, 0x9AA7B8); }
        const float at[4] = {c.name, c.modified, c.type, c.size};
        for (int k = 0; k < 4; k++) {
            if (!s.cell[k]) continue;
            g.brush->SetColor(D2D1::ColorF(k ? 0x5B6675 : 0x18202B));
            x->DrawTextLayout(D2D1::Point2F(at[k], y), s.cell[k].Get(), g.brush.Get());
        }
    }
    // Header last, so rows slide under it.
    Fill(0, 0, g.w, kHeadH, 0xF4F6F9);
    Fill(0, kHeadH - 1, g.w, kHeadH, 0xD9DEE6);
    g.brush->SetColor(D2D1::ColorF(0x5B6675));
    auto head = [&](const wchar_t* t, float l, float r, IDWriteTextFormat* f) {
        x->DrawText(t, (UINT32)wcslen(t), f, D2D1::RectF(l, 0, r, kHeadH), g.brush.Get());
    };
    head(L"Name", c.name, c.modified, g.minor.Get()); head(L"Modified", c.modified, c.type, g.minor.Get());
    head(L"Type", c.type, c.size, g.minor.Get()); head(L"Size", c.size, c.end, g.right.Get());
    if (MaxScroll() > 0) {
        double t, h; BarThumb(t, h);
        const float l = g.w - kBarW + 3;
        g.brush->SetColor(D2D1::ColorF(g_dragBar ? 0x6B7686 : 0xB4BDC9));
        x->FillRoundedRectangle(D2D1::RoundedRect(D2D1::RectF(l, (float)(kHeadH + t + 2), g.w - 3, (float)(kHeadH + t + h - 2)), 4, 4), g.brush.Get());
    }
    HRESULT hr = x->EndDraw();
    if (SUCCEEDED(hr)) hr = g.chain->Present(1, 0);
    return hr;
}

std::wstring Commas(size_t v) {
    std::wstring s = std::to_wstring(v);
    for (int i = (int)s.size() - 3; i > 0; i -= 3) s.insert((size_t)i, L",");
    return s;
}
void SetStatus(const std::wstring& s) { SetWindowTextW(g_status, s.c_str()); }
void UpdateButtons();
void ShowResults();
void StepAfterFrame(double now);

void Render() {
    g_dirty = false;
    if (!g.target && FAILED(MakeGpu())) return;
    const double t0 = NowMs();
    if (FAILED(Draw())) { if (FAILED(MakeGpu()) || FAILED(Draw())) return; }
    const double now = NowMs();
    if (g_startMs < 0) g_startMs = MsSinceProcessStart();
    if (g_waitFirst && !g_rows.empty()) { g_open.first = now - g_open.start; g_waitFirst = false; }
    if (g_waitFull) { g_open.full = now - g_open.start; g_waitFull = false; g_waitFirst = false; }
    if ((g_step == Step::Steady || g_step == Step::Sweep) && !g_scrolls.empty()) {
        auto& s = g_scrolls.back();
        if (g_lastPresent > 0) s.gaps.push_back(now - g_lastPresent);
        s.work.push_back(now - t0);
        g_lastPresent = now;
    }
    StepAfterFrame(now);
}

// ---- opening a folder -----------------------------------------------------
void OpenFolder(const std::wstring& path) {
    const uint32_t gen = ++g_generation;
    g_path = path;
    g_rows.clear(); g_arenas.clear(); ForgetText();
    g_scroll = g_target = 0; g_hover = -1;
    g_open = OpenTiming{};
    g_open.start = NowMs();
    g_waitFirst = true; g_waitFull = false; g_loading = true;
    g_dirty = true;
    HWND to = g_list;
    std::thread([path, gen, to] {
        ReadFolder(path, gen, g_generation, [to](std::unique_ptr<Batch> b) {
            if (PostMessageW(to, WM_BATCH, 0, (LPARAM)b.get())) b.release();
        });
    }).detach();
}

void OnBatch(std::unique_ptr<Batch> b) {
    if (b->generation != g_generation) return;
    if (!b->final) {
        g_rows.insert(g_rows.end(), b->rows.begin(), b->rows.end());
        g_arenas.push_back(b->arenas[0]);
        g_dirty = true;
        return;
    }
    if (b->error) {
        g_loading = g_waitFirst = false; g_step = Step::Idle;
        SetStatus(b->error == ERROR_ACCESS_DENIED ? L"Windows did not allow opening this folder."
                  : b->error == ERROR_NOT_READY   ? L"This drive is not ready."
                                                  : L"This folder could not be opened (Windows error " + std::to_wstring(b->error) + L").");
        UpdateButtons();
        if (g_opt.automatic) ExitProcess(3);
        return;
    }
    g_rows.swap(b->rows);
    g_arenas = std::move(b->arenas);
    ForgetText();
    g_loading = false;
    g_open.rows = g_rows.size(); g_open.read = b->readMs; g_open.sort = b->sortMs;
    g_waitFull = true; g_dirty = true;
}

// ---- the test: opens, then two scrolls ------------------------------------
double RefreshMs() {
    DWM_TIMING_INFO t{}; t.cbSize = sizeof t;
    LARGE_INTEGER f; QueryPerformanceFrequency(&f);
    if (SUCCEEDED(DwmGetCompositionTimingInfo(nullptr, &t)) && t.qpcRefreshPeriod)
        return t.qpcRefreshPeriod * 1000.0 / f.QuadPart;
    return 1000.0 / 60;
}

void Finish(ScrollTiming& s) {
    if (s.gaps.empty()) return;
    s.shown = (int)s.gaps.size();
    for (double d : s.gaps) s.missed += std::max(0, (int)std::lround(d / s.refresh) - 1);
    auto v = s.gaps; std::sort(v.begin(), v.end());
    s.worst = v.back(); s.p99 = v[(size_t)((v.size() - 1) * 0.99)];
    for (double d : s.work) { s.meanWork += d; s.maxWork = std::max(s.maxWork, d); }
    s.meanWork /= s.work.size();
}

void StartScroll(Step step, const char* name) {
    g_scroll = g_target = 0;
    ScrollTiming s; s.name = name; s.refresh = RefreshMs();
    g_scrolls.push_back(std::move(s));
    g_lastPresent = 0; g_step = step; g_stepAt = NowMs(); g_dirty = true;
}

void StartTest(int runs, bool scroll) {
    g_opens.clear(); g_scrolls.clear();
    g_runsLeft = runs; g_opt.scroll = scroll;
    g_step = Step::Opening;
    SetStatus(L"Testing. Leave the mouse alone for about 20 seconds.");
    UpdateButtons();
    OpenFolder(g_opt.folder);
}

void EndTest() {
    g_step = Step::Idle; g_scroll = g_target = 0; g_dirty = true;
    g_open.rows = (size_t)-1;                              // keep the "Done" line
    SetStatus(L"Done. The results are on the right. You can scroll the list yourself now.");
    UpdateButtons(); ShowResults();
}

void StepAfterFrame(double now) {
    if (g_step == Step::Idle) {
        if (g_open.full >= 0 && g_open.rows != (size_t)-1) {           // a plain open
            wchar_t t[200];
            swprintf(t, 200, L"%ls items. First rows after %.0f ms, full sorted list after %.0f ms.", Commas(g_open.rows).c_str(), g_open.first < 0 ? g_open.full : g_open.first, g_open.full);
            SetStatus(t); UpdateButtons();
            g_open.rows = (size_t)-1;
        }
        return;
    }
    if (g_step == Step::Opening && g_open.full >= 0) {
        if (g_open.first < 0) g_open.first = g_open.full;
        g_opens.push_back(g_open);
        g_step = Step::PauseAfterOpen; g_stepAt = now;
    }
}

// Called every time round the loop. Moves the test on and animates scrolling.
void Tick() {
    static double last = 0;
    const double now = NowMs(), dt = std::min(100.0, now - last);
    last = now;
    switch (g_step) {
    case Step::PauseAfterOpen:
        if (now - g_stepAt < 700) return;
        if (--g_runsLeft > 0) { g_step = Step::Opening; OpenFolder(g_opt.folder); }
        else if (g_opt.scroll) StartScroll(Step::Steady, "steady");
        else EndTest();
        return;
    case Step::Steady: {
        const double t = now - g_stepAt;
        if (t >= kSteadyMs) { Finish(g_scrolls.back()); g_step = Step::PauseAfterSteady; g_stepAt = now; return; }
        g_scroll = g_target = std::min(MaxScroll(), t / 1000 * kSteadySpeed); g_dirty = true;
        return;
    }
    case Step::PauseAfterSteady:
        if (now - g_stepAt >= 500) StartScroll(Step::Sweep, "sweep");
        return;
    case Step::Sweep: {
        const double t = now - g_stepAt;
        if (t >= kSweepMs) { Finish(g_scrolls.back()); EndTest(); return; }
        g_scroll = g_target = MaxScroll() * t / kSweepMs; g_dirty = true;
        return;
    }
    default: break;
    }
    g_target = std::clamp(g_target, 0.0, MaxScroll());
    if (g_scroll != g_target) {                                        // wheel: glide to the target
        g_scroll += (g_target - g_scroll) * (1 - std::exp(-dt / 45));
        if (std::fabs(g_target - g_scroll) < 0.4) g_scroll = g_target;
        g_dirty = true;
    }
}
bool Animating() { return g_step != Step::Idle || g_scroll != g_target; }

// ---- results --------------------------------------------------------------
std::wstring ResultsText() {
    std::wstring o; wchar_t t[400];
    auto add = [&](auto... a) { swprintf(t, std::size(t), a...); o += t; o += L"\r\n"; };
    if (g_opens.empty()) return L"";
    add(L"FILE LIST SPEED TEST");
    add(L"%ls files", Commas(g_opens[0].rows).c_str());
    add(L"");
    add(L"OPENING          first    full");
    add(L"                  rows    list");
    for (size_t i = 0; i < g_opens.size(); i++)
        add(L"%ls  %6.0f  %6.0f ms", i == 0 ? L"First open    " : (L"Open again " + std::to_wstring(i) + L"  ").c_str(), g_opens[i].first, g_opens[i].full);
    double busy = 0; for (auto& r : g_opens) busy = std::max(busy, r.busy);
    add(L""); add(L"Longest time the window was"); add(L"busy while opening: %.0f ms", busy);
    for (auto& s : g_scrolls) {
        add(L"");
        add(s.name[1] == 't' ? L"FAST SCROLLING" : L"TOP TO BOTTOM IN 5 SECONDS");
        add(L"Frames on time   %5.1f%%", 100.0 * s.shown / std::max(1, s.shown + s.missed));
        add(L"Frames missed    %d of %d", s.missed, s.shown + s.missed);
        add(L"Slowest frame    %.0f ms", s.worst);
        add(L"Work per frame   %.1f ms", s.meanWork);
        add(L"Screen refresh   %.0f a second", 1000 / s.refresh);
    }
    add(L""); add(L"App start to window: %.0f ms", g_startMs);
    add(L""); add(L"THIS PC");
    add(L"%ls", DescribePc().c_str());
    add(L"Graphics: %ls", g.adapter.c_str());
    add(L"");
    o += L"To time a true first open, restart the PC, open this app and press \"2. Run the test\" before anything else.";
    return o;
}

std::string Json() {
    std::string o = "{\n"; char t[512];
    auto esc = [](std::string s) { std::string r; for (char c : s) { if (c == '"' || c == '\\') r += '\\'; r += c; } return r; };
    o += "  \"pc\": \"" + esc(Utf8(DescribePc())) + "\",\n  \"graphics\": \"" + esc(Utf8(g.adapter)) + "\",\n";
    snprintf(t, sizeof t, "  \"startMs\": %.1f,\n  \"listPx\": [%.0f, %.0f],\n  \"opens\": [", g_startMs, g.w * g.scale, g.h * g.scale); o += t;
    for (size_t i = 0; i < g_opens.size(); i++) {
        auto& r = g_opens[i];
        snprintf(t, sizeof t, "%s\n    {\"rows\": %zu, \"firstMs\": %.2f, \"fullMs\": %.2f, \"readMs\": %.2f, \"sortMs\": %.2f, \"busyMs\": %.2f}",
                 i ? "," : "", r.rows, r.first, r.full, r.read, r.sort, r.busy); o += t;
    }
    o += "\n  ],\n  \"scrolls\": [";
    for (size_t i = 0; i < g_scrolls.size(); i++) {
        auto& s = g_scrolls[i];
        snprintf(t, sizeof t, "%s\n    {\"name\": \"%s\", \"refreshMs\": %.3f, \"frames\": %d, \"missed\": %d, \"p99Ms\": %.2f, \"worstMs\": %.2f, \"meanWorkMs\": %.2f, \"maxWorkMs\": %.2f}",
                 i ? "," : "", s.name, s.refresh, s.shown, s.missed, s.p99, s.worst, s.meanWork, s.maxWork); o += t;
    }
    return o + "\n  ]\n}\n";
}

void ShowResults() {
    SetWindowTextW(g_results, ResultsText().c_str());
    if (g_opt.automatic) {
        if (!g_opt.json.empty() && !WriteUtf8(g_opt.json, Json())) ExitProcess(4);
        PostMessageW(g_main, WM_CLOSE, 0, 0);
    }
}

// ---- buttons --------------------------------------------------------------
void UpdateButtons() {
    const bool idle = g_step == Step::Idle && !g_job, ready = idle && TestFilesReady(g_place, g_opt.count);
    const bool any = GetFileAttributesW(g_place.folder.c_str()) != INVALID_FILE_ATTRIBUTES;
    auto on = [](int id, bool v) { EnableWindow(g_buttons[id - IDC_MAKE], v); };
    on(IDC_MAKE, idle && !ready); on(IDC_RUN, ready); on(IDC_OPEN, ready); on(IDC_OTHER, idle);
    on(IDC_SHOW, ready); on(IDC_COPY, idle && !g_opens.empty()); on(IDC_REMOVE, idle && any);
}

void StartJob(bool make) {
    g_job = new Progress; g_jobIsMake = make; g_jobStart = NowMs();
    if (!make) { ++g_generation; g_rows.clear(); g_arenas.clear(); ForgetText(); g_scroll = g_target = 0; g_dirty = true; }
    UpdateButtons();
    SetTimer(g_main, IDT_PROGRESS, 100, nullptr);
    std::thread([make] {
        auto* m = new std::wstring(make ? MakeTestFiles(g_place, g_opt.count, *g_job) : RemoveTestFiles(g_place, g_opt.count, *g_job));
        PostMessageW(g_main, WM_JOBDONE, 0, (LPARAM)m);
    }).detach();
}

void CopyResults() {
    const std::wstring s = ResultsText();
    if (!OpenClipboard(g_main)) return;
    EmptyClipboard();
    if (HGLOBAL h = GlobalAlloc(GMEM_MOVEABLE, (s.size() + 1) * sizeof(wchar_t))) {
        memcpy(GlobalLock(h), s.c_str(), (s.size() + 1) * sizeof(wchar_t)); GlobalUnlock(h);
        if (!SetClipboardData(CF_UNICODETEXT, h)) GlobalFree(h);
    }
    CloseClipboard();
    SetStatus(L"Results copied.");
}

void PickFolder() {
    ComPtr<IFileOpenDialog> d;
    if (FAILED(CoCreateInstance(CLSID_FileOpenDialog, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&d)))) return;
    DWORD o; d->GetOptions(&o); d->SetOptions(o | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM);
    ComPtr<IShellItem> item; wchar_t* p = nullptr;
    if (FAILED(d->Show(g_main)) || FAILED(d->GetResult(&item)) || FAILED(item->GetDisplayName(SIGDN_FILESYSPATH, &p))) return;
    OpenFolder(p); CoTaskMemFree(p);
}

void Command(int id) {
    if (!IsWindowEnabled(g_buttons[id - IDC_MAKE])) return;
    switch (id) {
    case IDC_MAKE: StartJob(true); break;
    case IDC_RUN: StartTest(g_opt.runs, true); break;
    case IDC_OPEN: OpenFolder(g_opt.folder); break;
    case IDC_OTHER: PickFolder(); break;
    case IDC_SHOW: {
        if (PIDLIST_ABSOLUTE id2 = ILCreateFromPathW(g_place.folder.c_str())) { SHOpenFolderAndSelectItems(id2, 0, nullptr, 0); ILFree(id2); }
        break;
    }
    case IDC_COPY: CopyResults(); break;
    case IDC_REMOVE:
        if (MessageBoxW(g_main, L"Remove the 100,000 test files this app made? Nothing else is touched.", L"File list speed test", MB_OKCANCEL | MB_ICONQUESTION) == IDOK) StartJob(false);
        break;
    }
}

// ---- windows --------------------------------------------------------------
int Px(int v) { return MulDiv(v, GetDpiForWindow(g_main), 96); }

void Layout() {
    RECT r; GetClientRect(g_main, &r);
    const int widths[7] = {150, 130, 130, 160, 150, 100, 130};
    int x = Px(10);
    for (int i = 0; i < 7; i++) { MoveWindow(g_buttons[i], x, Px(10), Px(widths[i]), Px(30), TRUE); x += Px(widths[i] + 6); }
    MoveWindow(g_status, Px(12), Px(48), r.right - Px(24), Px(20), TRUE);
    const int side = Px(290), top = Px(74);
    MoveWindow(g_list, 0, top, std::max(1L, r.right - side), std::max(1L, r.bottom - top), TRUE);
    MoveWindow(g_results, r.right - side + Px(10), top + Px(8), side - Px(16), std::max(1L, r.bottom - top - Px(12)), TRUE);
}

void Fonts() {
    if (g_font) DeleteObject(g_font);
    if (g_mono) DeleteObject(g_mono);
    g_font = CreateFontW(-Px(13), 0, 0, 0, 400, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    g_mono = CreateFontW(-Px(12), 0, 0, 0, 400, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Consolas");
    for (HWND b : g_buttons) SendMessageW(b, WM_SETFONT, (WPARAM)g_font, TRUE);
    SendMessageW(g_status, WM_SETFONT, (WPARAM)g_font, TRUE);
    SendMessageW(g_results, WM_SETFONT, (WPARAM)g_mono, TRUE);
}

LRESULT CALLBACK ListProc(HWND h, UINT m, WPARAM w, LPARAM l) {
    const float mx = GET_X_LPARAM(l) / g.scale, my = GET_Y_LPARAM(l) / g.scale;
    const bool testing = g_step != Step::Idle;
    switch (m) {
    case WM_BATCH: OnBatch(std::unique_ptr<Batch>((Batch*)l)); return 0;
    case WM_PAINT: ValidateRect(h, nullptr); Render(); return 0;
    case WM_ERASEBKGND: return 1;
    case WM_SIZE: ResizeGpu(); return 0;
    case WM_GETDLGCODE: return DLGC_WANTARROWS;
    case WM_MOUSEWHEEL: {
        if (testing) return 0;
        UINT lines = 3; SystemParametersInfoW(SPI_GETWHEELSCROLLLINES, 0, &lines, 0);
        const double step = lines == WHEEL_PAGESCROLL ? ViewH() : lines * kRowH;
        g_target = std::clamp(g_target - GET_WHEEL_DELTA_WPARAM(w) / 120.0 * step, 0.0, MaxScroll());
        return 0;
    }
    case WM_KEYDOWN: {
        if (testing) return 0;
        double t = g_target;
        switch (w) {
        case VK_DOWN: t += kRowH; break;   case VK_UP: t -= kRowH; break;
        case VK_NEXT: t += ViewH(); break; case VK_PRIOR: t -= ViewH(); break;
        case VK_F5: Command(IDC_OPEN); return 0;
        case VK_HOME: t = 0; break;        case VK_END: t = MaxScroll(); break;
        default: return DefWindowProcW(h, m, w, l);
        }
        g_target = std::clamp(t, 0.0, MaxScroll());
        return 0;
    }
    case WM_LBUTTONDOWN: {
        SetFocus(h);
        if (testing || mx < g.w - kBarW || MaxScroll() <= 0) return 0;
        double top, height; BarThumb(top, height);
        const double y = my - kHeadH;
        g_dragOffset = (y >= top && y < top + height) ? y - top : height / 2;
        g_dragBar = true; SetCapture(h);
        [[fallthrough]];
    }
    case WM_MOUSEMOVE: {
        if (g_dragBar) {
            double top, height; BarThumb(top, height);
            g_scroll = g_target = std::clamp((my - kHeadH - g_dragOffset) / std::max(1.0, ViewH() - height), 0.0, 1.0) * MaxScroll();
            g_dirty = true;
        } else if (!testing) {
            const int64_t i = my < kHeadH || mx > g.w - kBarW ? -1 : (int64_t)((g_scroll + my - kHeadH) / kRowH);
            const int hover = i >= 0 && i < (int64_t)g_rows.size() ? (int)i : -1;
            if (hover != g_hover) { g_hover = hover; g_dirty = true; }
            TRACKMOUSEEVENT t{sizeof t, TME_LEAVE, h, 0}; TrackMouseEvent(&t);
        }
        return 0;
    }
    case WM_MOUSELEAVE: if (g_hover >= 0) { g_hover = -1; g_dirty = true; } return 0;
    case WM_LBUTTONUP: if (g_dragBar) { g_dragBar = false; ReleaseCapture(); g_dirty = true; } return 0;
    case WM_CAPTURECHANGED: g_dragBar = false; g_dirty = true; return 0;
    }
    return DefWindowProcW(h, m, w, l);
}

LRESULT CALLBACK MainProc(HWND h, UINT m, WPARAM w, LPARAM l) {
    switch (m) {
    case WM_COMMAND: if (HIWORD(w) == BN_CLICKED && LOWORD(w) >= IDC_MAKE && LOWORD(w) <= IDC_REMOVE) Command(LOWORD(w)); return 0;
    case WM_SIZE: if (g_results && w != SIZE_MINIMIZED) Layout(); return 0;
    case WM_GETMINMAXINFO: ((MINMAXINFO*)l)->ptMinTrackSize = {MulDiv(1030, GetDpiForWindow(h), 96), MulDiv(520, GetDpiForWindow(h), 96)}; return 0;
    case WM_DPICHANGED: { auto* r = (RECT*)l; SetWindowPos(h, nullptr, r->left, r->top, r->right - r->left, r->bottom - r->top, SWP_NOZORDER | SWP_NOACTIVATE); Fonts(); Layout(); return 0; }
    case WM_MOUSEWHEEL: case WM_KEYDOWN: return SendMessageW(g_list, m, w, l);
    case WM_CTLCOLORSTATIC: SetBkColor((HDC)w, RGB(255, 255, 255)); return (LRESULT)GetStockObject(WHITE_BRUSH);
    case WM_TIMER:
        if (g_job) {
            wchar_t t[160]; swprintf(t, 160, L"%ls %ls of %ls test files. This can take a few minutes.", g_jobIsMake ? L"Making" : L"Removing", Commas(std::min(g_job->done.load(), g_opt.count)).c_str(), Commas(g_opt.count).c_str());
            SetStatus(t);
        }
        return 0;
    case WM_JOBDONE: {
        std::unique_ptr<std::wstring> e((std::wstring*)l);
        KillTimer(h, IDT_PROGRESS);
        delete g_job; g_job = nullptr;
        if (!e->empty()) SetStatus(*e);
        else if (g_jobIsMake) SetStatus(L"100,000 test files are ready. Now press \"2. Run the test\".");
        else SetStatus(L"The test files are gone. You can delete this app too.");
        UpdateButtons();
        return 0;
    }
    case WM_CLOSE:
        if (g_job) { g_job->cancel = true; SetStatus(L"Stopping..."); return 0; }   // close again once it has stopped
        DestroyWindow(h); return 0;
    case WM_DESTROY: ++g_generation; PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(h, m, w, l);
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE, PWSTR, int show) {
    g_place = DefaultTestPlace();
    g_opt.folder = g_place.folder;
    int n = 0; wchar_t** a = CommandLineToArgvW(GetCommandLineW(), &n);
    std::wstring make, remove;
    for (int i = 1; i < n; i++) {
        const std::wstring s = a[i];
        const bool more = i + 1 < n;
        if (s == L"--auto") g_opt.automatic = true;
        else if (s == L"--no-scroll") g_opt.scroll = false;
        else if (s == L"--runs" && more) g_opt.runs = std::max(1, _wtoi(a[++i]));
        else if (s == L"--count" && more) g_opt.count = std::clamp(_wtoi(a[++i]), 1, 1000000);
        else if (s == L"--root" && more) { g_place.root = a[++i]; g_place.folder = g_place.root + L"\\100000 test files"; g_opt.folder = g_place.folder; }
        else if (s == L"--folder" && more) g_opt.folder = a[++i];
        else if (s == L"--json" && more) g_opt.json = a[++i];
        else if (s == L"--make") make = L"y";
        else if (s == L"--remove") remove = L"y";
        else return 2;
    }
    LocalFree(a);
    if (!make.empty() || !remove.empty()) {                            // no window: used by the build machine
        Progress p;
        const std::wstring e = make.empty() ? RemoveTestFiles(g_place, g_opt.count, p) : MakeTestFiles(g_place, g_opt.count, p);
        if (!e.empty() && !g_opt.json.empty()) WriteUtf8(g_opt.json, Utf8(e));
        return e.empty() ? 0 : 1;
    }

    if (FAILED(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE))) return 1;
    INITCOMMONCONTROLSEX ic{sizeof ic, ICC_STANDARD_CLASSES}; InitCommonControlsEx(&ic);
    WNDCLASSEXW c{}; c.cbSize = sizeof c; c.hInstance = inst; c.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    c.lpfnWndProc = MainProc; c.lpszClassName = L"FileListSpeedTest"; c.hbrBackground = (HBRUSH)GetStockObject(WHITE_BRUSH);
    c.hIcon = LoadIconW(inst, MAKEINTRESOURCEW(1)); RegisterClassExW(&c);
    c.lpfnWndProc = ListProc; c.lpszClassName = L"FileListSpeedTestList"; c.hbrBackground = nullptr; c.hIcon = nullptr; RegisterClassExW(&c);

    g_main = CreateWindowExW(0, L"FileListSpeedTest", L"File list speed test", WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN, CW_USEDEFAULT, CW_USEDEFAULT, 100, 100, nullptr, nullptr, inst, nullptr);
    const wchar_t* names[7] = {L"1. Make test files", L"2. Run the test", L"Open test folder", L"Open another folder...", L"Show in File Explorer", L"Copy results", L"Remove test files"};
    for (int i = 0; i < 7; i++)
        g_buttons[i] = CreateWindowExW(0, L"BUTTON", names[i], WS_CHILD | WS_VISIBLE | WS_TABSTOP, 0, 0, 0, 0, g_main, (HMENU)(INT_PTR)(IDC_MAKE + i), inst, nullptr);
    g_status = CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_ENDELLIPSIS | SS_NOPREFIX, 0, 0, 0, 0, g_main, (HMENU)IDC_STATUS, inst, nullptr);
    g_list = CreateWindowExW(0, L"FileListSpeedTestList", L"", WS_CHILD | WS_VISIBLE | WS_TABSTOP, 0, 0, 10, 10, g_main, nullptr, inst, nullptr);
    g_results = CreateWindowExW(0, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_VSCROLL | ES_MULTILINE | ES_READONLY, 0, 0, 0, 0, g_main, (HMENU)IDC_RESULTS, inst, nullptr);
    Fonts();
    MONITORINFO mi{}; mi.cbSize = sizeof mi;                            // centered, and never taller than the screen
    GetMonitorInfoW(MonitorFromWindow(g_main, MONITOR_DEFAULTTONEAREST), &mi);
    const RECT& wa = mi.rcWork;
    const int ww = std::min<int>(Px(1180), wa.right - wa.left), wh = std::min<int>(Px(760), wa.bottom - wa.top);
    SetWindowPos(g_main, nullptr, wa.left + (wa.right - wa.left - ww) / 2, wa.top + (wa.bottom - wa.top - wh) / 2, ww, wh, SWP_NOZORDER);
    Layout();
    if (FAILED(MakeGpu())) { if (g_opt.automatic) return 5; MessageBoxW(g_main, L"Windows graphics could not start, so this test can't run on this PC.", L"File list speed test", MB_ICONERROR); return 1; }
    const bool ready = TestFilesReady(g_place, g_opt.count);
    SetStatus(ready ? L"The test files are ready. Press \"2. Run the test\"." : L"Press \"1. Make test files\". They go in a new folder of this app's own and use about 100 MB until you remove them.");
    UpdateButtons();
    ShowWindow(g_main, g_opt.automatic ? SW_SHOWNORMAL : show);
    SetForegroundWindow(g_main); SetFocus(g_list);
    if (g_opt.automatic) StartTest(g_opt.runs, g_opt.scroll);

    for (;;) {
        // Every wait in this app happens here, never while handling a message.
        const bool draw = g_dirty || Animating();
        if (draw && g.wait) {
            HANDLE w = g.wait;
            for (;;) {
                const DWORD r = MsgWaitForMultipleObjectsEx(1, &w, 1000, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
                if (r != WAIT_OBJECT_0 + 1) break;                     // the screen is ready (or 1 s passed)
                const double t = NowMs(); MSG m;
                while (PeekMessageW(&m, nullptr, 0, 0, PM_REMOVE)) {
                    if (m.message == WM_QUIT) return 0;
                    if (!IsDialogMessageW(g_main, &m)) { TranslateMessage(&m); DispatchMessageW(&m); }
                }
                g_open.busy = std::max(g_open.busy, g_open.full < 0 ? NowMs() - t : 0);
            }
            const double t = NowMs();
            Tick();
            Render();
            if (g_step == Step::PauseAfterOpen && !g_opens.empty() && g_stepAt >= t) g_opens.back().busy = std::max(g_opens.back().busy, NowMs() - t);
            else if (g_open.full < 0) g_open.busy = std::max(g_open.busy, NowMs() - t);
        } else {
            MSG m;
            if (GetMessageW(&m, nullptr, 0, 0) <= 0) return 0;
            const double t = NowMs();
            if (!IsDialogMessageW(g_main, &m)) { TranslateMessage(&m); DispatchMessageW(&m); }
            if (g_open.full < 0) g_open.busy = std::max(g_open.busy, NowMs() - t);
        }
    }
}
