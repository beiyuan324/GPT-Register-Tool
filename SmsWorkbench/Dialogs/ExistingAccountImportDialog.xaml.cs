using SmsWorkbench.Localization;

namespace SmsWorkbench.Dialogs
{
    public partial class ExistingAccountImportDialog : Window
    {
        private readonly Func<string, int, string, string, CancellationToken, Task<string>> importAccounts;
        private CancellationTokenSource? activeCancellation;

        public ExistingAccountImportDialog(
            Window owner,
            int defaultWorkers,
            Func<string, int, string, string, CancellationToken, Task<string>> importAccounts)
        {
            InitializeComponent();
            WindowThemeService.Attach(this);
            Owner = owner;
            this.importAccounts = importAccounts;
            WorkerTextBox.Text = Math.Clamp(defaultWorkers, 1, 16).ToString(CultureInfo.InvariantCulture);
            NetworkModeComboBox.SelectionChanged += (_, _) => UpdateProxyInput();
            Closing += HandleClosing;
            Closed += (_, _) =>
            {
                AccountsTextBox.Clear();
                FixedProxyTextBox.Clear();
            };
        }

        private async void BrowseButton_Click(object sender, RoutedEventArgs e)
        {
            var picker = new Microsoft.Win32.OpenFileDialog
            {
                Title = Loc.T("选择 TXT 文件"),
                Filter = Loc.T("文本文件 (*.txt)|*.txt|所有文件 (*.*)|*.*"),
            };
            if (picker.ShowDialog(this) != true) return;
            try
            {
                AccountsTextBox.Text = await File.ReadAllTextAsync(picker.FileName, Encoding.UTF8);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                StatusTextBlock.Text = Loc.T("读取文件失败：") + SensitiveDataSanitizer.Redact(ex.Message);
            }
        }

        private async void StartButton_Click(object sender, RoutedEventArgs e)
        {
            if (activeCancellation != null) return;
            if (string.IsNullOrWhiteSpace(AccountsTextBox.Text))
            {
                StatusTextBlock.Text = Loc.T("请先粘贴账号文本或选择 TXT 文件。");
                AccountsTextBox.Focus();
                return;
            }
            if (!int.TryParse(WorkerTextBox.Text, out int workers) || workers < 1 || workers > 16)
            {
                StatusTextBlock.Text = Loc.T("并发数必须为 1 到 16。");
                WorkerTextBox.Focus();
                return;
            }

            string networkMode = (string)((ComboBoxItem)NetworkModeComboBox.SelectedItem).Tag;
            string fixedProxy = FixedProxyTextBox.Text.Trim();
            if (networkMode == "fixed" && fixedProxy.Length == 0)
            {
                StatusTextBlock.Text = Loc.T("请填写固定代理地址。");
                FixedProxyTextBox.Focus();
                return;
            }

            using var cancellation = new CancellationTokenSource();
            activeCancellation = cancellation;
            SetBusy(true);
            ResultsTextBox.Clear();
            StatusTextBlock.Text = Loc.T("正在登录并验证账号，详细进度见主窗口日志…");
            try
            {
                string result = await importAccounts(AccountsTextBox.Text, workers, networkMode, fixedProxy, cancellation.Token);
                using var document = JsonDocument.Parse(result);
                JsonElement root = document.RootElement;
                if (root.TryGetProperty("error", out JsonElement error))
                {
                    StatusTextBlock.Text = error.GetString();
                    return;
                }
                StatusTextBlock.Text = Loc.F(
                    "账号导入完成：成功 {0}，失败 {1}，跳过 {2}。",
                    root.GetProperty("success").GetInt32(),
                    root.GetProperty("failed").GetInt32(),
                    root.GetProperty("skipped").GetInt32());
                var lines = new List<string>();
                foreach (JsonElement item in root.GetProperty("results").EnumerateArray())
                {
                    bool skipped = item.TryGetProperty("skipped", out JsonElement skippedValue) && skippedValue.GetBoolean();
                    string status = item.GetProperty("ok").GetBoolean()
                        ? Loc.T("导入成功")
                        : skipped ? Loc.T("已跳过") : Loc.T("导入失败");
                    string line = Loc.F(
                        "第 {0} 行 · {1} · {2}",
                        item.GetProperty("line").GetInt32(),
                        item.GetProperty("email").GetString(),
                        status);
                    if (item.TryGetProperty("error", out JsonElement reason))
                        line += " · " + reason.GetString();
                    lines.Add(line);
                }
                ResultsTextBox.Text = string.Join(Environment.NewLine, lines);
            }
            catch (OperationCanceledException)
            {
                StatusTextBlock.Text = Loc.T("导入已取消，已保存的账号仍保留。");
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException
                or InvalidOperationException or TimeoutException)
            {
                StatusTextBlock.Text = Loc.T("账号导入失败：") + SensitiveDataSanitizer.Redact(ex.Message);
            }
            finally
            {
                activeCancellation = null;
                SetBusy(false);
            }
        }

        private void UpdateProxyInput()
        {
            var mode = (ComboBoxItem)NetworkModeComboBox.SelectedItem;
            FixedProxyPanel.Visibility = (string)mode.Tag == "fixed" ? Visibility.Visible : Visibility.Collapsed;
        }

        private void SetBusy(bool busy)
        {
            StartButton.IsEnabled = !busy;
            BrowseButton.IsEnabled = !busy;
            AccountsTextBox.IsEnabled = !busy;
            WorkerTextBox.IsEnabled = !busy;
            NetworkModeComboBox.IsEnabled = !busy;
            FixedProxyTextBox.IsEnabled = !busy;
            CloseButton.Content = Loc.T(busy ? "取消" : "关闭");
            BusyProgressBar.IsIndeterminate = busy;
            BusyProgressBar.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
        }

        private void CloseButton_Click(object sender, RoutedEventArgs e)
        {
            if (activeCancellation != null)
                activeCancellation.Cancel();
            else
                Close();
        }

        private void HandleClosing(object? sender, CancelEventArgs e)
        {
            if (activeCancellation == null) return;
            e.Cancel = true;
            activeCancellation.Cancel();
            StatusTextBlock.Text = Loc.T("正在取消导入，请等待当前请求结束…");
        }
    }
}
