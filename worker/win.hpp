#pragma once
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <sddl.h>
#include <bcrypt.h>
#include <cstdio>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>
#include <memory>

inline void need(bool ok, const char* label) {
    if (!ok) throw std::runtime_error(std::string(label) + "/" + std::to_string(GetLastError()));
}
struct Handle {
    HANDLE h{};
    Handle() = default;
    explicit Handle(HANDLE value): h(value) {}
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
    void close() {
        if (h) { HANDLE old=h; h=nullptr; need(CloseHandle(old), "close"); }
    }
    ~Handle() { if(h) CloseHandle(h); }
};
struct Sid {
    PSID p{};
    explicit Sid(const wchar_t* text) { need(ConvertStringSidToSidW(text,&p),"sid"); }
    ~Sid() { LocalFree(p); }
};
inline std::wstring executable() {
    wchar_t path[32768];
    DWORD n=GetModuleFileNameW(nullptr,path,32768);
    need(n && n<32768,"exe");
    return {path,n};
}
inline void fips_gate() {
    BOOLEAN enabled=TRUE;
    need(BCryptGetFipsAlgorithmMode(&enabled)>=0 && !enabled,"fips-gate");
}
inline unsigned long long birth(HANDLE process) {
    FILETIME b{},e{},k{},u{};
    need(GetProcessTimes(process,&b,&e,&k,&u),"birth");
    return (uint64_t(b.dwHighDateTime)<<32)|b.dwLowDateTime;
}
void execute_frozen(HANDLE source);
void check_worker(HANDLE process,HANDLE job);
struct Selection { HANDLE file{}, result{}; };
void broker(HANDLE source, const std::string& nonce, Selection selected);
