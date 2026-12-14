// Windows qualification host. The generated catalogue describes this test installation.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <bcrypt.h>
#include <Python.h>
#include <Hacl_Hash_SHA2.h>
#include <cstdio>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>
#include <algorithm>
#include <cwchar>

struct Asset {
    const wchar_t *path;
    DWORD volume;
    uint64_t id, size, created, written;
    unsigned char digest[32];
    bool directory;
};
#include "p1_assets.h"

static void require(bool condition, const char *error) {
    if (!condition) throw std::runtime_error(error);
}

static uint64_t words(DWORD hi, DWORD lo) {
    return (uint64_t(hi) << 32) | lo;
}

static DWORD parent_process() {
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    require(snapshot != INVALID_HANDLE_VALUE, "observer-snapshot");
    PROCESSENTRY32W entry{};
    entry.dwSize = sizeof(entry);
    DWORD parent = 0;
    for (BOOL present = Process32FirstW(snapshot, &entry); present; present = Process32NextW(snapshot, &entry)) {
        if (entry.th32ProcessID == GetCurrentProcessId()) {
            parent = entry.th32ParentProcessID;
            break;
        }
    }
    require(CloseHandle(snapshot) && parent != 0, "observer-snapshot");
    return parent;
}

struct Sources {
    std::vector<HANDLE> handles;
    std::vector<HMODULE> libraries;

    void hold(const Asset &a) {
        DWORD access = a.directory ? FILE_READ_ATTRIBUTES : GENERIC_READ;
        DWORD shares = a.directory ? FILE_SHARE_READ | FILE_SHARE_WRITE : FILE_SHARE_READ;
        HANDLE handle = CreateFileW(a.path, access, shares, nullptr, OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT | (a.directory ? FILE_FLAG_BACKUP_SEMANTICS : 0), nullptr);
        require(handle != INVALID_HANDLE_VALUE, "asset-open");
        handles.push_back(handle);
        BY_HANDLE_FILE_INFORMATION i{};
        require(GetFileInformationByHandle(handle, &i) != 0, "asset-information");
        require(!(i.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) &&
                bool(i.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) == a.directory, "asset-type");
        require(i.dwVolumeSerialNumber == a.volume && words(i.nFileIndexHigh, i.nFileIndexLow) == a.id &&
                words(i.ftCreationTime.dwHighDateTime, i.ftCreationTime.dwLowDateTime) == a.created,
                "asset-identity");
        if (a.directory) return;
        require(i.nNumberOfLinks == 1 && words(i.nFileSizeHigh, i.nFileSizeLow) == a.size &&
                words(i.ftLastWriteTime.dwHighDateTime, i.ftLastWriteTime.dwLowDateTime) == a.written,
                "asset-version");
        require(a.size <= 64ull * 1024 * 1024, "asset-size");
        std::vector<unsigned char> bytes(static_cast<size_t>(a.size));
        DWORD read = 0;
        require(ReadFile(handle, bytes.data(), static_cast<DWORD>(bytes.size()), &read, nullptr) &&
                read == a.size, "asset-read");
        unsigned char observed[32]{};
        Hacl_Hash_SHA2_hash_256(observed, bytes.data(), read);
        require(std::equal(observed, observed + 32, a.digest), "asset-hash");
    }

    HMODULE load(const wchar_t *path) {
        HMODULE module = LoadLibraryExW(path, nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        require(module != nullptr, "runtime-load");
        libraries.push_back(module);
        wchar_t actual[32768];
        DWORD n = GetModuleFileNameW(module, actual, 32768);
        require(n && n < 32768 && _wcsicmp(actual, path) == 0, "runtime-location");
        return module;
    }

    bool release() {
        bool ok = true;
        while (!libraries.empty()) {
            if (!FreeLibrary(libraries.back())) ok = false;
            libraries.pop_back();
        }
        while (!handles.empty()) {
            if (!CloseHandle(handles.back())) ok = false;
            handles.pop_back();
        }
        return ok;
    }
    ~Sources() { release(); }
};

template<class T> static T symbol(HMODULE module, const char *name) {
    auto address = GetProcAddress(module, name);
    require(address != nullptr, "runtime-symbol");
    return reinterpret_cast<T>(address);
}

static void check(PyStatus status) {
    require(status._type == 0, "runtime-configuration");
}

constexpr bool fips_allows(NTSTATUS status, BOOLEAN enabled) { return status >= 0 && enabled == FALSE; }
static_assert(!fips_allows(-1, FALSE) && !fips_allows(0, TRUE) && fips_allows(0, FALSE));

static int run_python(HMODULE python, bool authorized) {
    const auto init_config = symbol<decltype(&PyConfig_InitIsolatedConfig)>(python, "PyConfig_InitIsolatedConfig");
    const auto set = symbol<decltype(&PyConfig_SetString)>(python, "PyConfig_SetString");
    const auto append = symbol<decltype(&PyWideStringList_Append)>(python, "PyWideStringList_Append");
    const auto initialize = symbol<decltype(&Py_InitializeFromConfig)>(python, "Py_InitializeFromConfig");
    const auto clear = symbol<decltype(&PyConfig_Clear)>(python, "PyConfig_Clear");
    const auto run = symbol<decltype(&PyRun_SimpleStringFlags)>(python, "PyRun_SimpleStringFlags");
    const auto finalize = symbol<decltype(&Py_FinalizeEx)>(python, "Py_FinalizeEx");
    PyConfig config;
    init_config(&config);
    try {
        config.site_import = config.user_site_directory = config.use_environment = config.write_bytecode = 0;
        config.safe_path = 1;
        config.module_search_paths_set = 1;
        config.pathconfig_warnings = 0;
        config.parse_argv = 0;
        check(set(&config, &config.program_name, host_path));
        check(set(&config, &config.executable, host_path));
        check(set(&config, &config.home, runtime_root));
        check(append(&config.module_search_paths, archive_path));
        check(initialize(&config));
    } catch (...) {
        clear(&config);
        throw;
    }
    clear(&config);
    int result = run(bootstrap, nullptr);
    if (result == 0)
        result = run(authorized ? live_entry : "sciauto_p1_session.run()", nullptr);
    const int ended = finalize();
    return result == 0 && ended == 0 ? 0 : 1;
}

static bool matches_grant(DWORD pid, Sources &sources) {
    if (!grant_pid || grant_pid != pid) return false;
    HANDLE caller = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid);
    require(caller != nullptr, "grant-process");
    sources.handles.push_back(caller);
    FILETIME born{}, exited{}, kernel{}, user{};
    require(GetProcessTimes(caller, &born, &exited, &kernel, &user) != 0, "grant-process-time");
    return WaitForSingleObject(caller, 0) == WAIT_TIMEOUT &&
           words(born.dwHighDateTime, born.dwLowDateTime) == grant_birth;
}

int wmain(int argc, wchar_t **argv) {
    Sources sources;
    try {
        require(argc >= 2 && wcscmp(argv[1], L"--qualification") == 0, "entry-arguments");
        require(argc == 3 && *argv[2] && wcsspn(argv[2], L"0123456789") == wcslen(argv[2]), "observer-argument");
        const auto declared = wcstoull(argv[2], nullptr, 10);
        require(declared > 0 && declared <= MAXDWORD, "observer-argument");
        require(GetFileType(GetStdHandle(STD_INPUT_HANDLE)) == FILE_TYPE_PIPE &&
                GetFileType(GetStdHandle(STD_OUTPUT_HANDLE)) == FILE_TYPE_PIPE, "observer-pipes");
        DWORD input_owner = 0, output_owner = 0;
        require(GetNamedPipeServerProcessId(GetStdHandle(STD_INPUT_HANDLE), &input_owner) &&
                GetNamedPipeServerProcessId(GetStdHandle(STD_OUTPUT_HANDLE), &output_owner) &&
                input_owner == output_owner && input_owner == declared && input_owner == parent_process(), "observer-identity");
        wchar_t image[32768];
        DWORD n = GetModuleFileNameW(nullptr, image, 32768);
        require(n && n < 32768 && _wcsicmp(image, host_path) == 0, "entry-location");
        require(SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32) != 0, "dll-search");
        BOOLEAN fips = TRUE;
        NTSTATUS fips_status = BCryptGetFipsAlgorithmMode(&fips);
        require(fips_allows(fips_status, fips), "system-fips");
        for (const Asset &asset : assets) sources.hold(asset);
        HMODULE python = nullptr;
        for (const wchar_t *path : library_paths) {
            HMODULE module = sources.load(path);
            if (_wcsicmp(path, python_path) == 0) python = module;
        }
        require(python != nullptr, "interpreter-missing");
        std::printf("{\"event\":\"source-ready\",\"pid\":%lu,\"observer_pid\":%lu,\"assets\":%zu}\n",
                    GetCurrentProcessId(), input_owner, sources.handles.size());
        std::fflush(stdout);
        int code = run_python(python, matches_grant(input_owner, sources));
        require(sources.release(), "source-release");
        std::puts("{\"event\":\"source-released\",\"retained\":0}");
        std::fflush(stdout);
        return code;
    } catch (const std::exception &error) {
        // All named failure strings above are fixed and contain no data from the service.
        std::fprintf(stderr, "SCIAuto Native rejected startup or shutdown (%s)\n", error.what());
        return 2;
    }
}
