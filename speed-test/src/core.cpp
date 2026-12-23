#include "core.h"
#include <algorithm>
#include <cwctype>
#include <iterator>
#include <thread>

double NowMs() {
    static const double perMs = [] {
        LARGE_INTEGER f; QueryPerformanceFrequency(&f); return f.QuadPart / 1000.0;
    }();
    LARGE_INTEGER t; QueryPerformanceCounter(&t);
    return t.QuadPart / perMs;
}

double MsSinceProcessStart() {
    FILETIME c, e, k, u, n;
    if (!GetProcessTimes(GetCurrentProcess(), &c, &e, &k, &u)) return 0;
    GetSystemTimePreciseAsFileTime(&n);
    auto t = [](FILETIME f) { return ((int64_t)f.dwHighDateTime << 32) | f.dwLowDateTime; };
    return (t(n) - t(c)) / 10000.0;
}

// ---- sorting --------------------------------------------------------------
static inline bool Digit(wchar_t c) { return c >= L'0' && c <= L'9'; }

// Both names must already be upper-cased.
int NaturalCompare(const wchar_t* a, size_t na, const wchar_t* b, size_t nb) {
    size_t i = 0, j = 0;
    while (i < na && j < nb) {
        if (Digit(a[i]) && Digit(b[j])) {
            size_t za = i, zb = j;
            while (za < na && a[za] == L'0') za++;
            while (zb < nb && b[zb] == L'0') zb++;
            size_t ea = za, eb = zb;
            while (ea < na && Digit(a[ea])) ea++;
            while (eb < nb && Digit(b[eb])) eb++;
            if (ea - za != eb - zb) return ea - za < eb - zb ? -1 : 1;
            for (; za < ea; za++, zb++)
                if (a[za] != b[zb]) return a[za] < b[zb] ? -1 : 1;
            i = ea; j = eb;
        } else {
            if (a[i] != b[j]) return a[i] < b[j] ? -1 : 1;
            i++; j++;
        }
    }
    if (na - i != nb - j) return na - i < nb - j ? -1 : 1;
    if (na != nb) return na < nb ? -1 : 1;   // "a01" and "a1": fewer zeros first
    return 0;
}

static std::vector<Row> SortRows(const std::vector<Row>& rows) {
    struct Key { uint32_t row, off, len; bool file; };
    std::vector<wchar_t> upper;
    size_t total = 0;
    for (auto& r : rows) total += r.len;
    upper.reserve(total);
    std::vector<Key> keys;
    keys.reserve(rows.size());
    for (uint32_t i = 0; i < rows.size(); i++) {
        keys.push_back({i, (uint32_t)upper.size(), rows[i].len, !rows[i].IsDir()});
        upper.insert(upper.end(), rows[i].name, rows[i].name + rows[i].len);
    }
    if (!upper.empty()) CharUpperBuffW(upper.data(), (DWORD)upper.size());
    const wchar_t* u = upper.data();
    std::sort(keys.begin(), keys.end(), [u](const Key& a, const Key& b) {
        if (a.file != b.file) return !a.file;
        int c = NaturalCompare(u + a.off, a.len, u + b.off, b.len);
        return c ? c < 0 : a.row < b.row;
    });
    std::vector<Row> out;
    out.reserve(rows.size());
    for (auto& k : keys) out.push_back(rows[k.row]);
    return out;
}

// ---- reading --------------------------------------------------------------
void ReadFolder(const std::wstring& path, uint32_t gen, const std::atomic<uint32_t>& current,
                const std::function<void(std::unique_ptr<Batch>)>& post) {
    const double t0 = NowMs();
    auto fail = [&](DWORD e) {
        auto b = std::make_unique<Batch>();
        b->generation = gen; b->final = true; b->error = e;
        post(std::move(b));
    };
    std::wstring full = path;
    if (full.size() > 240 && full.rfind(L"\\\\", 0) != 0) full = L"\\\\?\\" + full;
    HANDLE h = CreateFileW(full.c_str(), FILE_LIST_DIRECTORY,
                           FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                           OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, nullptr);
    if (h == INVALID_HANDLE_VALUE) return fail(GetLastError());

    std::vector<Row> all;
    std::vector<Arena> arenas;
    std::vector<uint64_t> buf(1 << 17);              // 1 MB, 8-byte aligned
    DWORD use = 64 * 1024;                           // small first read: rows sooner
    DWORD err = 0;
    for (bool first = true;; first = false) {
        if (current.load() != gen) { CloseHandle(h); return; }
        if (!GetFileInformationByHandleEx(h, first ? FileFullDirectoryRestartInfo : FileFullDirectoryInfo,
                                          buf.data(), use)) {
            err = GetLastError();
            if (err == ERROR_NO_MORE_FILES) err = 0;
            break;
        }
        auto arena = std::make_shared<std::vector<wchar_t>>();
        arena->resize(use / sizeof(wchar_t));        // names always fit
        wchar_t* w = arena->data();
        auto b = std::make_unique<Batch>();
        b->generation = gen;
        auto* p = reinterpret_cast<const BYTE*>(buf.data());
        for (;;) {
            auto* f = reinterpret_cast<const FILE_FULL_DIR_INFO*>(p);
            const uint32_t n = f->FileNameLength / sizeof(wchar_t);
            const bool dots = (n == 1 && f->FileName[0] == L'.') ||
                              (n == 2 && f->FileName[0] == L'.' && f->FileName[1] == L'.');
            // Same rule as Explorer and Adukku by default: leave hidden items out.
            if (!dots && !(f->FileAttributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))) {
                std::copy_n(f->FileName, n, w);
                b->rows.push_back({w, n, f->FileAttributes, (uint64_t)f->EndOfFile.QuadPart,
                                   f->LastWriteTime.QuadPart});
                w += n;
            }
            if (!f->NextEntryOffset) break;
            p += f->NextEntryOffset;
        }
        all.insert(all.end(), b->rows.begin(), b->rows.end());
        arenas.push_back(arena);
        b->arenas.push_back(arena);
        if (!b->rows.empty()) post(std::move(b));
        use = 1024 * 1024;
    }
    CloseHandle(h);
    const double t1 = NowMs();

    auto b = std::make_unique<Batch>();
    b->generation = gen; b->final = true; b->error = err;
    b->rows = SortRows(all);
    b->arenas = std::move(arenas);
    b->readMs = t1 - t0;
    b->sortMs = NowMs() - t1;
    if (current.load() == gen) post(std::move(b));
}

// ---- test files -----------------------------------------------------------
TestPlace DefaultTestPlace() {
    wchar_t v[MAX_PATH * 2];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", v, (DWORD)std::size(v));
    if (!n || n >= std::size(v)) return {};
    std::wstring root = std::wstring(v, n) + L"\\FileListSpeedTest";
    return {root, root + L"\\100000 test files"};
}

static uint32_t Mix(uint32_t x) {
    x ^= x >> 16; x *= 0x7feb352dU; x ^= x >> 15; x *= 0x846ca68bU; x ^= x >> 16; return x;
}

std::wstring TestFileName(int i) {
    static const wchar_t* words[] = {L"Invoice", L"Meeting notes", L"Holiday plan", L"Budget", L"Recipe",
                                     L"Project report", L"Letter", L"Shopping list", L"Backup log", L"Class notes"};
    static const wchar_t* ext[] = {L".txt", L".csv", L".log", L".md", L".json", L".xml"};
    const uint32_t m = Mix((uint32_t)i + 1);
    return std::wstring(words[m % 10]) + L" " + std::to_wstring(i + 1) + ext[(m >> 8) % 6];
}

static bool PlainFolder(const std::wstring& p) {     // exists, and is not a link elsewhere
    DWORD a = GetFileAttributesW(p.c_str());
    return a != INVALID_FILE_ATTRIBUTES && (a & FILE_ATTRIBUTE_DIRECTORY) && !(a & FILE_ATTRIBUTE_REPARSE_POINT);
}

static std::wstring ErrorText(DWORD e) {
    wchar_t* m = nullptr;
    FormatMessageW(FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
                   nullptr, e, 0, (LPWSTR)&m, 0, nullptr);
    std::wstring s = m ? m : L"";
    LocalFree(m);
    while (!s.empty() && (s.back() == L'\r' || s.back() == L'\n' || s.back() == L' ')) s.pop_back();
    return s.empty() ? L"Windows error " + std::to_wstring(e) + L"." : s;
}

// Runs work(i) for every file on a few threads. Stops at the first error.
static DWORD ForEachFile(int count, Progress& pr, const std::function<DWORD(int)>& work) {
    std::atomic<int> next{0};
    std::atomic<DWORD> err{0};
    std::vector<std::thread> pool;
    const unsigned n = std::clamp(std::thread::hardware_concurrency(), 2u, 8u);
    for (unsigned t = 0; t < n; t++) pool.emplace_back([&] {
        for (int i; !err && !pr.cancel && (i = next++) < count;) {
            if (DWORD e = work(i)) { DWORD none = 0; err.compare_exchange_strong(none, e); }
            pr.done++;
        }
    });
    for (auto& t : pool) t.join();
    return err;
}

std::wstring MakeTestFiles(const TestPlace& p, int count, Progress& pr) {
    if (p.folder.empty()) return L"Windows did not give a place for the test files.";
    for (auto* d : {&p.root, &p.folder})
        if (!CreateDirectoryW(d->c_str(), nullptr)) {
            const DWORD e = GetLastError();
            if (!PlainFolder(*d)) return L"Could not make the test folder. " + ErrorText(e);
        }
    if (!PlainFolder(p.root) || !PlainFolder(p.folder)) return L"The test folder is a link to somewhere else, so nothing was made.";
    static const char text[] = "Test file for the file list speed test. Safe to delete. ";
    std::string body;
    while (body.size() < 400) body += text;
    FILETIME nowFt; GetSystemTimeAsFileTime(&nowFt);
    const int64_t now = ((int64_t)nowFt.dwHighDateTime << 32) | nowFt.dwLowDateTime;
    DWORD e = ForEachFile(count, pr, [&](int i) -> DWORD {
        const std::wstring f = p.folder + L"\\" + TestFileName(i);
        // CREATE_NEW: an existing file is never opened or overwritten.
        HANDLE h = CreateFileW(f.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (h == INVALID_HANDLE_VALUE) return GetLastError() == ERROR_FILE_EXISTS ? 0 : GetLastError();
        const uint32_t m = Mix((uint32_t)i + 77);
        DWORD wrote, error = 0;
        if (!WriteFile(h, body.data(), m % 400, &wrote, nullptr)) error = GetLastError();
        const int64_t when = now - (int64_t)(m % (3 * 365 * 24 * 60)) * 60 * 10000000LL;  // last 3 years
        FILETIME ft{(DWORD)when, (DWORD)(when >> 32)};
        SetFileTime(h, nullptr, nullptr, &ft);
        CloseHandle(h);
        return error;
    });
    if (e) return L"Stopped while making files. " + ErrorText(e);
    if (pr.cancel) return L"Stopped before all the files were made.";
    return L"";
}

std::wstring RemoveTestFiles(const TestPlace& p, int count, Progress& pr) {
    if (GetFileAttributesW(p.folder.c_str()) == INVALID_FILE_ATTRIBUTES) return L"";
    if (!PlainFolder(p.root) || !PlainFolder(p.folder)) return L"The test folder is a link to somewhere else, so nothing was removed.";
    // Only the exact names this app makes. Anything else in the folder stays,
    // and then the folder stays too.
    DWORD e = ForEachFile(count, pr, [&](int i) -> DWORD {
        const std::wstring f = p.folder + L"\\" + TestFileName(i);
        if (DeleteFileW(f.c_str())) return 0;
        const DWORD g = GetLastError();
        return g == ERROR_FILE_NOT_FOUND ? 0 : g;
    });
    if (e) return L"Some test files could not be removed. " + ErrorText(e);
    if (pr.cancel) return L"Stopped before all the test files were removed.";
    if (!RemoveDirectoryW(p.folder.c_str())) return L"The test files are gone, but the folder has something else in it, so the folder was left.";
    if (p.root == DefaultTestPlace().root) RemoveDirectoryW(p.root.c_str());   // only if empty
    return L"";
}

bool TestFilesReady(const TestPlace& p, int count) {
    if (!PlainFolder(p.folder)) return false;
    // Checked without listing the folder, so the first open stays a first open.
    for (int i : {0, count / 2, count - 1})
        if (GetFileAttributesW((p.folder + L"\\" + TestFileName(i)).c_str()) == INVALID_FILE_ATTRIBUTES) return false;
    return true;
}

// ---- small helpers --------------------------------------------------------
std::wstring DescribePc() {
    wchar_t cpu[128] = L"Unknown processor"; DWORD n = sizeof cpu;
    RegGetValueW(HKEY_LOCAL_MACHINE, L"HARDWARE\\DESCRIPTION\\System\\CentralProcessor\\0", L"ProcessorNameString",
                 RRF_RT_REG_SZ, nullptr, cpu, &n);
    std::wstring name = cpu;
    while (!name.empty() && name.back() == L' ') name.pop_back();
    MEMORYSTATUSEX ms{}; ms.dwLength = sizeof ms; GlobalMemoryStatusEx(&ms);
    SYSTEM_INFO si; GetNativeSystemInfo(&si);
    wchar_t build[32] = L"?"; n = sizeof build;
    RegGetValueW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion", L"CurrentBuildNumber",
                 RRF_RT_REG_SZ, nullptr, build, &n);
    wchar_t out[512];
    swprintf(out, std::size(out), L"%ls, %lu threads, %.0f GB memory, Windows build %ls", name.c_str(),
             si.dwNumberOfProcessors, ms.ullTotalPhys / 1073741824.0, build);
    return out;
}

std::string Utf8(const std::wstring& s) {
    int n = WideCharToMultiByte(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0, nullptr, nullptr);
    std::string o(n, 0);
    WideCharToMultiByte(CP_UTF8, 0, s.data(), (int)s.size(), o.data(), n, nullptr, nullptr);
    return o;
}

bool WriteUtf8(const std::wstring& path, const std::string& text) {
    HANDLE h = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    DWORD w; BOOL ok = WriteFile(h, text.data(), (DWORD)text.size(), &w, nullptr);
    CloseHandle(h);
    return ok && w == text.size();
}
