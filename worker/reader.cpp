#include "win.hpp"
#include <Python.h>
#include <Hacl_Hash_SHA2.h>
#include <algorithm>
#include <cstring>
#include "binding.hpp"

template<class T> static T symbol(HMODULE lib,const char* name) {
    auto p=GetProcAddress(lib,name);
    need(p!=nullptr,name);
    return reinterpret_cast<T>(p);
}
#define PY(name) symbol<decltype(&name)>(lib,#name)

static void okay(PyStatus status) { need(status._type==0,"python-config"); }

struct Library {
    HMODULE h{};
    explicit Library(const std::wstring& path) {
        h=LoadLibraryExW(path.c_str(),nullptr,LOAD_LIBRARY_SEARCH_SYSTEM32);
        need(h!=nullptr,"pinned-runtime-load");
        wchar_t actual[32768];
        DWORD n=GetModuleFileNameW(h,actual,32768);
        need(n && n<32768 && !_wcsicmp(path.c_str(),actual),"pinned-runtime-path");
    }
    ~Library(){FreeLibrary(h);}
};

static void run_python(const std::string& code) {
    const auto exe=executable(), dir=exe.substr(0,exe.find_last_of(L'\\'));
    const auto zip=dir+L"\\encodings.zip", dll=dir+L"\\python312.dll";
    need(SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32),"dll-search");
    Library crt(dir+L"\\vcruntime140.dll"), crt1(dir+L"\\vcruntime140_1.dll"), python(dll);
    HMODULE lib=python.h;
    PyConfig conf;
    PY(PyConfig_InitIsolatedConfig)(&conf);
    try {
        conf.site_import=conf.user_site_directory=conf.use_environment=conf.write_bytecode=conf.parse_argv=0;
        conf.safe_path=conf.module_search_paths_set=1;
        conf.pathconfig_warnings=0;
        okay(PY(PyConfig_SetString)(&conf,&conf.home,dir.c_str()));
        okay(PY(PyConfig_SetString)(&conf,&conf.executable,exe.c_str()));
        okay(PY(PyConfig_SetString)(&conf,&conf.program_name,exe.c_str()));
        okay(PY(PyWideStringList_Append)(&conf.module_search_paths,zip.c_str()));
        okay(PY(Py_InitializeFromConfig)(&conf));
    } catch(...) { PY(PyConfig_Clear)(&conf); throw; }
    PY(PyConfig_Clear)(&conf);
    int result=PY(PyRun_SimpleStringFlags)(code.c_str(),nullptr);
    int finalized=PY(Py_FinalizeEx)();
    need(result==0 && finalized==0,"frozen-result");
}

static std::string source_bytes(HANDLE file,BY_HANDLE_FILE_INFORMATION& info) {
    need(GetFileInformationByHandle(file,&info) && info.nNumberOfLinks==1 &&
        !(info.dwFileAttributes&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT)),"source-object");
    need(!info.nFileSizeHigh && info.nFileSizeLow==source_length,"source-size");
    LARGE_INTEGER zero{};
    need(SetFilePointerEx(file,zero,nullptr,FILE_BEGIN),"source-offset");
    std::string body(source_length,0);
    DWORD got=0;
    need(ReadFile(file,body.data(),source_length,&got,nullptr) && got==source_length,"source-read");
    unsigned char sum[32];
    Hacl_Hash_SHA2_hash_256(sum,reinterpret_cast<unsigned char*>(body.data()),got);
    need(std::equal(sum,sum+32,source_hash),"source-digest");
    return body;
}

static void optical(HANDLE file) {
    DWORD flags=0;
    wchar_t fs[32]{}, path[512]{};
    need(GetVolumeInformationByHandleW(file,nullptr,0,nullptr,nullptr,&flags,fs,32),"source-volume");
    need((flags&FILE_READ_ONLY_VOLUME) && !_wcsicmp(fs,L"UDF"),"read-only-UDF");
    DWORD n=GetFinalPathNameByHandleW(file,path,512,VOLUME_NAME_GUID);
    need(n && n<512,"source-path");
    std::wstring value(path,n);
    const std::wstring suffix=L"\\worker\\version.py";
    need(value.size()==48+suffix.size() && value.rfind(L"\\\\?\\Volume{",0)==0 &&
        value[47]==L'}' && !_wcsicmp(value.c_str()+48,suffix.c_str()),"optical-member");
    auto root=value.substr(0,49);
    need(GetDriveTypeW(root.c_str())==DRIVE_CDROM,"optical-type");
}

void execute_frozen(HANDLE source) {
    optical(source);
    BY_HANDLE_FILE_INFORMATION info{};
    auto body=source_bytes(source,info);
    fips_gate();
    printf("SOURCE %lu %llu %lu %s\n",info.dwVolumeSerialNumber,
           (uint64_t(info.nFileIndexHigh)<<32)|info.nFileIndexLow,info.nFileSizeLow,source_hex);
    fflush(stdout);
    run_python(body);
}

static HANDLE inherited(const wchar_t* value) {
    wchar_t* end=nullptr;
    auto raw=wcstoull(value,&end,10);
    need(raw && *end==0,"inherited-handle");
    return reinterpret_cast<HANDLE>(uintptr_t(raw));
}

static Selection selection(int argc,wchar_t** argv,int first) {
    if(argc==first) return {};
    need(argc==first+2,"selection-arguments");
    return {inherited(argv[first]),inherited(argv[first+1])};
}

static void read_selected(Selection selected) {
    BY_HANDLE_FILE_INFORMATION info{};
    need(GetFileType(selected.file)==FILE_TYPE_DISK && GetFileInformationByHandle(selected.file,&info)
         && info.nNumberOfLinks==1 && !(info.dwFileAttributes&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT)),
         "selected-object");
    need(!info.nFileSizeHigh && info.nFileSizeLow<=1048576,"selected-size");
    const DWORD size=info.nFileSizeLow;
    auto data=static_cast<unsigned char*>(MapViewOfFile(selected.result,FILE_MAP_WRITE,0,0,size?size:1));
    need(data!=nullptr,"selected-result-map");
    DWORD got=0;
    const bool read=ReadFile(selected.file,data,size,&got,nullptr) && got==size;
    unsigned char hash[32]{};
    if(read) Hacl_Hash_SHA2_hash_256(hash,data,got);
    need(UnmapViewOfFile(data),"selected-result-unmap");
    need(read,"selected-read");
    printf("DATA %lu %llu %lu ",info.dwVolumeSerialNumber,
           (uint64_t(info.nFileIndexHigh)<<32)|info.nFileIndexLow,size);
    for(auto byte:hash) printf("%02x",unsigned(byte));
    printf("\n"); fflush(stdout);
}

int wmain(int argc,wchar_t** argv) {
    try {
        if(argc>=2 && std::wstring(argv[1])==L"--worker") {
            Selection selected=selection(argc,argv,2);
            check_worker(GetCurrentProcess(),nullptr);
            execute_frozen(GetStdHandle(STD_INPUT_HANDLE));
            if(selected.file) read_selected(selected);
        } else {
            need(argc>=4 && std::wstring(argv[1])==L"--broker","arguments");
            Selection selected=selection(argc,argv,4);
            std::wstring nonce=argv[3];
            need(nonce.size()==32 && nonce.find_first_not_of(L"0123456789abcdef")==nonce.npos,"request-id");
            HANDLE source=inherited(argv[2]);
            std::string id;
            for(auto ch:nonce) id.push_back(static_cast<char>(ch));
            broker(source,id,selected);
        }
        return 0;
    } catch(const std::exception& e) {
        fprintf(stderr,"SCIAuto: %s\n",e.what());
        return 1;
    }
}
