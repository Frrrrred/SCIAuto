#include "win.hpp"
#include <io.h>
#include <fcntl.h>

static void restricted(Handle& token) {
    Handle base;
    need(OpenProcessToken(GetCurrentProcess(),TOKEN_DUPLICATE|TOKEN_QUERY|TOKEN_ASSIGN_PRIMARY|TOKEN_ADJUST_DEFAULT,&base.h),"open-token");
    Sid admin(L"S-1-5-32-544"), rc(L"S-1-5-12"), users(L"S-1-5-32-545"), low(L"S-1-16-4096");
    alignas(void*) unsigned char session[256]{};
    DWORD used=0;
    need(GetTokenInformation(base.h,TokenLogonSid,session,sizeof(session),&used),"logon-session");
    auto groups=reinterpret_cast<TOKEN_GROUPS*>(session);
    need(groups->GroupCount==1,"logon-count");
    // Windows consults Everyone on shared kernel objects during process initialization.
    Sid world(L"S-1-1-0");
    SID_AND_ATTRIBUTES disable{admin.p,0}, limits[]={{rc.p,0},{users.p,0},{world.p,0},{groups->Groups[0].Sid,0}};
    need(CreateRestrictedToken(base.h,DISABLE_MAX_PRIVILEGE,1,&disable,0,nullptr,4,limits,&token.h),"restrict");
    TOKEN_MANDATORY_LABEL label{{low.p,SE_GROUP_INTEGRITY}};
    need(SetTokenInformation(token.h,TokenIntegrityLevel,&label,sizeof(label)+GetLengthSid(low.p)),"low");
}

struct Startup {
    STARTUPINFOEXW si{};
    std::vector<unsigned char> bytes;
    Startup() {
        SIZE_T size=0;
        InitializeProcThreadAttributeList(nullptr,4,0,&size);
        bytes.resize(size);
        si.lpAttributeList=reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(bytes.data());
        need(InitializeProcThreadAttributeList(si.lpAttributeList,4,0,&size),"attributes");
        si.StartupInfo.cb=sizeof(si);
    }
    void set(DWORD_PTR key, void* value, SIZE_T size) {
        need(UpdateProcThreadAttribute(si.lpAttributeList,0,key,value,size,nullptr,nullptr),"attribute");
    }
    ~Startup() { DeleteProcThreadAttributeList(si.lpAttributeList); }
};

static void configure_job(HANDLE job) {
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE|JOB_OBJECT_LIMIT_ACTIVE_PROCESS|
        JOB_OBJECT_LIMIT_PROCESS_MEMORY|JOB_OBJECT_LIMIT_PROCESS_TIME;
    limits.BasicLimitInformation.ActiveProcessLimit=1;
    limits.BasicLimitInformation.PerProcessUserTimeLimit.QuadPart=5*10000000LL;
    limits.ProcessMemoryLimit=128u<<20;
    need(SetInformationJobObject(job,JobObjectExtendedLimitInformation,&limits,sizeof(limits)),"job-limits");
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION actual{};
    need(QueryInformationJobObject(job,JobObjectExtendedLimitInformation,&actual,sizeof(actual),nullptr) &&
        (actual.BasicLimitInformation.LimitFlags&limits.BasicLimitInformation.LimitFlags)==limits.BasicLimitInformation.LimitFlags &&
        actual.BasicLimitInformation.ActiveProcessLimit==1 && actual.ProcessMemoryLimit==limits.ProcessMemoryLimit &&
        actual.BasicLimitInformation.PerProcessUserTimeLimit.QuadPart==limits.BasicLimitInformation.PerProcessUserTimeLimit.QuadPart,
        "actual-job-limits");
}

static void launch(HANDLE job,HANDLE source,HANDLE output,HANDLE token,Handle& process,Handle& thread,DWORD& pid,
                   Selection selected) {
    Startup start;
    HANDLE handles[]={source,output,GetStdHandle(STD_ERROR_HANDLE),selected.file,selected.result};
    size_t count=selected.file?5:3;
    for(size_t i=0;i<count;++i) need(SetHandleInformation(handles[i],HANDLE_FLAG_INHERIT,HANDLE_FLAG_INHERIT),"child-handle");
    start.si.StartupInfo.dwFlags=STARTF_USESTDHANDLES;
    start.si.StartupInfo.hStdInput=source;
    start.si.StartupInfo.hStdOutput=handles[1];
    start.si.StartupInfo.hStdError=handles[2];
    start.set(PROC_THREAD_ATTRIBUTE_HANDLE_LIST,handles,count*sizeof(HANDLE));
    start.set(PROC_THREAD_ATTRIBUTE_JOB_LIST,&job,sizeof(job));
    DWORD childPolicy=PROCESS_CREATION_CHILD_PROCESS_RESTRICTED;
    start.set(PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY,&childPolicy,sizeof(childPolicy));
    DWORD64 mitigation=PROCESS_CREATION_MITIGATION_POLICY_WIN32K_SYSTEM_CALL_DISABLE_ALWAYS_ON |
        PROCESS_CREATION_MITIGATION_POLICY_PROHIBIT_DYNAMIC_CODE_ALWAYS_ON;
    start.set(PROC_THREAD_ATTRIBUTE_MITIGATION_POLICY,&mitigation,sizeof(mitigation));
    PROCESS_INFORMATION info{};
    auto exe=executable(), cmd=L"\""+exe+L"\" --worker";
    if(selected.file) cmd+=L" "+std::to_wstring(reinterpret_cast<uintptr_t>(selected.file))
                          +L" "+std::to_wstring(reinterpret_cast<uintptr_t>(selected.result));
    wchar_t directory[MAX_PATH];
    need(GetSystemDirectoryW(directory,MAX_PATH)>0,"system-directory");
    wchar_t environment[]=L"SystemRoot=";
    wchar_t windows[MAX_PATH];
    need(GetWindowsDirectoryW(windows,MAX_PATH)>0,"windows-directory");
    std::wstring env=std::wstring(environment)+windows;
    env.push_back(0);
    need(CreateProcessAsUserW(token,exe.c_str(),cmd.data(),nullptr,nullptr,TRUE,
        EXTENDED_STARTUPINFO_PRESENT|CREATE_SUSPENDED|DETACHED_PROCESS|CREATE_UNICODE_ENVIRONMENT,
        env.data(),directory,&start.si.StartupInfo,&info),"create-worker");
    process.h=info.hProcess; thread.h=info.hThread; pid=info.dwProcessId;
}

void check_worker(HANDLE process,HANDLE job) {
    BOOL assigned=FALSE;
    need(IsProcessInJob(process,job,&assigned) && assigned,"assigned");
    Handle token;
    need(OpenProcessToken(process,TOKEN_QUERY,&token.h) && IsTokenRestricted(token.h),"restricted-worker");
    alignas(void*) unsigned char data[128]{};
    DWORD n=0;
    need(GetTokenInformation(token.h,TokenIntegrityLevel,data,sizeof(data),&n),"integrity");
    auto sid=reinterpret_cast<TOKEN_MANDATORY_LABEL*>(data)->Label.Sid;
    Sid low(L"S-1-16-4096");
    need(EqualSid(sid,low.p),"worker-low");
    TOKEN_MANDATORY_POLICY mandatory{};
    need(GetTokenInformation(token.h,TokenMandatoryPolicy,&mandatory,sizeof(mandatory),&n) &&
        (mandatory.Policy&TOKEN_MANDATORY_POLICY_NO_WRITE_UP),"no-write-up");
    alignas(void*) unsigned char groups[2048]{};
    need(GetTokenInformation(token.h,TokenRestrictedSids,groups,sizeof(groups),&n),"restricting-sids");
    auto restrictions=reinterpret_cast<TOKEN_GROUPS*>(groups);
    Sid rc(L"S-1-5-12");
    bool found=false;
    for(DWORD i=0;i<restrictions->GroupCount;i++) found|=EqualSid(rc.p,restrictions->Groups[i].Sid)!=FALSE;
    need(found && restrictions->GroupCount==4,"actual-restrictions");
    PROCESS_MITIGATION_SYSTEM_CALL_DISABLE_POLICY gui{};
    PROCESS_MITIGATION_DYNAMIC_CODE_POLICY code{};
    need(GetProcessMitigationPolicy(process,ProcessSystemCallDisablePolicy,&gui,sizeof(gui)) && gui.DisallowWin32kSystemCalls,"win32k");
    need(GetProcessMitigationPolicy(process,ProcessDynamicCodePolicy,&code,sizeof(code)) && code.ProhibitDynamicCode,"dynamic-code");
    PROCESS_MITIGATION_CHILD_PROCESS_POLICY child{};
    need(GetProcessMitigationPolicy(process,ProcessChildProcessPolicy,&child,sizeof(child)) && child.NoChildProcessCreation,"child-policy");
}

static void empty_job(HANDLE job) {
    JOBOBJECT_BASIC_ACCOUNTING_INFORMATION info{};
    const auto deadline=GetTickCount64()+2000;
    do {
        need(QueryInformationJobObject(job,JobObjectBasicAccountingInformation,&info,sizeof(info),nullptr),"job-accounting");
        if(info.TotalProcesses==1 && info.ActiveProcesses==0) return;
        Sleep(5);
    } while(GetTickCount64()<deadline);
    throw std::runtime_error("job-accounting/"+std::to_string(info.TotalProcesses)+"/"+std::to_string(info.ActiveProcesses));
}

void broker(HANDLE source,const std::string& nonce,Selection selected) {
    need(_setmode(_fileno(stdout),_O_BINARY)!=-1,"broker-output");
    Handle file(source), job(CreateJobObjectW(nullptr,nullptr)),token,process,thread,reader,writer;
    need(job.h!=nullptr,"job");
    configure_job(job.h);
    restricted(token);
    DWORD pid=0;
    need(CreatePipe(&reader.h,&writer.h,nullptr,4096),"result-pipe");
    Handle selection(selected.file), mapped(selected.result);
    launch(job.h,source,writer.h,token.h,process,thread,pid,selected);
    try {
        writer.close();
        check_worker(process.h,job.h);
        printf("READY %s %lu %llu %lu %llu\n",nonce.c_str(),pid,birth(process.h),GetCurrentProcessId(),birth(GetCurrentProcess()));
        fflush(stdout);
        int command=getchar();
        if(command=='G') {
            fips_gate();
            need(ResumeThread(thread.h)==1,"resume");
            printf("RESUMED %s\n",nonce.c_str()); fflush(stdout);
        } else {
            need(TerminateJobObject(job.h,17),"cancel");
        }
        need(WaitForSingleObject(process.h,8000)==WAIT_OBJECT_0,"worker-timeout");
        DWORD code=0;
        need(GetExitCodeProcess(process.h,&code),"worker-exit");
        if(command=='G' && code) fprintf(stderr,"worker exit %08lx\n",code);
        empty_job(job.h);
        char buffer[1024]; DWORD bytes=0;
        if(ReadFile(reader.h,buffer,sizeof(buffer),&bytes,nullptr)) {
            need(bytes<sizeof(buffer),"result-size");
            need(fwrite(buffer,1,bytes,stdout)==bytes,"result-forward");
            need(!ReadFile(reader.h,buffer,1,&bytes,nullptr) && GetLastError()==ERROR_BROKEN_PIPE,"result-eof");
        } else need(GetLastError()==ERROR_BROKEN_PIPE,"result-read");
        reader.close();
        selection.close(); mapped.close(); thread.close(); process.close(); token.close(); file.close(); job.close();
        printf("CLOSED %s %lu %lu\n",nonce.c_str(),pid,code); fflush(stdout);
        if(code!=(command=='G'?0u:17u)) throw std::runtime_error("business-exit/"+std::to_string(code));
    } catch(...) {
        if(job.h) { TerminateJobObject(job.h,18); WaitForSingleObject(process.h,8000); }
        throw;
    }
}
