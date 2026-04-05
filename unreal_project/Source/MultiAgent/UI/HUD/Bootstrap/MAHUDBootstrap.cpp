#include "MAHUDBootstrap.h"

#include "UI/HUD/Runtime/MAHUD.h"
#include "UI/Core/MAUIManager.h"
#include "UI/Core/Bootstrap/MAUIBootstrap.h"
#include "Misc/App.h"

DEFINE_LOG_CATEGORY_STATIC(LogMAHUDBootstrap, Log, All);

void FMAHUDBootstrap::InitializeHUD(AMAHUD* HUD) const
{
    if (!HUD)
    {
        return;
    }

    if (!FApp::CanEverRender())
    {
        UE_LOG(LogMAHUDBootstrap, Log, TEXT("InitializeHUD: Headless rendering detected, skipping HUD/UI bootstrap"));
        HUD->UIManager = nullptr;
        HUD->ViewCoordinator.SetUIManager(nullptr);
        return;
    }

    const FMAUIBootstrap UIBootstrap;
    HUD->UIManager = UIBootstrap.CreateAndInitializeUIManager(HUD);
    HUD->ViewCoordinator.SetUIManager(HUD->UIManager);
    HUD->LifecycleCoordinator.BindRuntimeDelegates(HUD);
}
