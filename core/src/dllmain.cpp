// wxhook.cpp — wxhook.dll 骨架：仅用于验证 MSVC v142 + CMake + Ninja 工具链。
// 真正的 hook 实现将在阶段 4 加入（hooks.cpp / send.cpp / ipc.cpp）。
#include <windows.h>

static HMODULE g_self = nullptr;
static volatile LONG g_state = 0;

extern "C" __declspec(dllexport) int __cdecl WXHOOK_Init(const wchar_t *pipe_name)
{
    if (pipe_name == nullptr || *pipe_name == L'\0')
        return -1;
    InterlockedExchange(&g_state, 1);
    return 0;
}

extern "C" __declspec(dllexport) int __cdecl WXHOOK_Unload(void)
{
    InterlockedExchange(&g_state, 0);
    if (g_self != nullptr)
    {
        FreeLibraryAndExitThread(g_self, 0);
    }
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID)
{
    if (reason == DLL_PROCESS_ATTACH)
    {
        g_self = instance;
        DisableThreadLibraryCalls(instance);
    }
    return TRUE;
}
