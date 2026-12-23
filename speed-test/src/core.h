// Shared pieces with no window code: timing, folder listing, test files.
#pragma once
#ifndef UNICODE
#define UNICODE
#define _UNICODE
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#define WIN32_LEAN_AND_MEAN
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#include <atomic>
#include <functional>
#include <memory>
#include <string>
#include <vector>

double NowMs();                       // steady clock, milliseconds
double MsSinceProcessStart();         // wall time since Windows created us

struct Row {
    const wchar_t* name;              // points into an Arena
    uint32_t len;
    uint32_t attrs;
    uint64_t size;
    int64_t  modified;                // FILETIME ticks (UTC)
    bool IsDir() const { return (attrs & FILE_ATTRIBUTE_DIRECTORY) != 0; }
};

using Arena = std::shared_ptr<std::vector<wchar_t>>;

struct Batch {                        // one message from the reader to the window
    uint32_t generation = 0;
    std::vector<Row> rows;
    std::vector<Arena> arenas;
    bool   final = false;             // rows are the whole list, sorted
    DWORD  error = 0;
    double readMs = 0, sortMs = 0;
};

// Reads a folder on the calling thread. Posts rows as they arrive, then the
// complete list sorted folders first, "file 2" before "file 10".
void ReadFolder(const std::wstring& path, uint32_t generation,
                const std::atomic<uint32_t>& current,
                const std::function<void(std::unique_ptr<Batch>)>& post);

int NaturalCompare(const wchar_t* a, size_t na, const wchar_t* b, size_t nb);

// ---- test files -----------------------------------------------------------
constexpr int kTestFiles = 100000;
struct TestPlace { std::wstring root, folder; };
TestPlace DefaultTestPlace();
std::wstring TestFileName(int i);

struct Progress { std::atomic<int> done{0}; std::atomic<bool> cancel{false}; };
// Both return an empty string on success, otherwise a sentence for the user.
std::wstring MakeTestFiles(const TestPlace& p, int count, Progress& pr);
std::wstring RemoveTestFiles(const TestPlace& p, int count, Progress& pr);
bool TestFilesReady(const TestPlace& p, int count);

std::wstring DescribePc();            // CPU, memory, Windows build. No names.
std::string  Utf8(const std::wstring& s);
bool WriteUtf8(const std::wstring& path, const std::string& text);
