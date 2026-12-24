using SmsWorkbench.Localization;

namespace SmsWorkbench.Views
{
    public partial class MainWindow
    {
        private void ImportExistingAccounts()
        {
            if (backendTasks.IsRunning)
            {
                ShowThemedInfoDialog(Loc.T("已有账号导入"), Loc.T("已有批次正在运行，请先取消或等待完成。"));
                return;
            }
            var dialog = new ExistingAccountImportDialog(this, Register.DefaultWorkerCount(), ImportExistingAccountsAsync);
            dialog.ShowDialog();
        }

        private async Task<string> ImportExistingAccountsAsync(
            string text, int workers, string networkMode, string fixedProxy, CancellationToken ct)
        {
            using var cancellation = CancellationTokenSource.CreateLinkedTokenSource(ct, _lifetimeCts.Token);
            string directory = Path.Combine(configDir, "tmp");
            Directory.CreateDirectory(directory);
            string inputPath = Path.Combine(directory, TransientArtifactCleanup.UniqueCredentialFileName("existing_accounts_"));
            try
            {
                await File.WriteAllTextAsync(inputPath, text, new UTF8Encoding(false), cancellation.Token);
                var args = new List<string>
                {
                    "--desktop-ipc",
                    "--import-existing-accounts", inputPath,
                    "--workers", workers.ToString(CultureInfo.InvariantCulture),
                    "--refresh-timeout", "180",
                    "--existing-account-network", networkMode,
                };
                if (networkMode == "pool")
                    BackendCommandPlanner.AppendProxyPool(args, GetRegistrationProxyPool());
                else if (networkMode == "fixed")
                    BackendCommandPlanner.AppendProxy(args, fixedProxy);
                return await RunBackendWithResultAsync(
                    Loc.T("已有账号导入"), args, BackendBatchCoordinator.BackendTaskTimeoutMs, cancellation.Token);
            }
            finally
            {
                TryDeleteFile(inputPath);
                RefreshPools();
            }
        }
    }
}
