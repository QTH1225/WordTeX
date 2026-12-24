using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("WordTeX")]
[assembly: AssemblyDescription("WordTeX — TeX your Word")]
[assembly: AssemblyProduct("WordTeX")]
[assembly: AssemblyCopyright("Copyright (C) 2026 WordTeX")]

namespace WordTeXLauncher
{
    internal static class Program
    {
        private const string DepsCheckCode =
            "import sys; assert sys.version_info >= (3, 10), f'Python {sys.version.split()[0]} < 3.10'; " +
            "import PyQt5.QtWidgets, PyQt5.QtNetwork, win32com.client, lxml.etree, latex2mathml";

        [STAThread]
        private static int Main(string[] args)
        {
            string appDir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location) ?? AppDomain.CurrentDomain.BaseDirectory;
            string entryPyw = Path.Combine(appDir, "WordTeX.pyw");
            if (!File.Exists(entryPyw))
            {
                MessageBox.Show(
                    "未找到主程序入口文件：\n" + entryPyw + "\n\n请重新运行 WordTeX 安装程序。",
                    "WordTeX 启动提示",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning);
                return 1;
            }

            string pythonw = ResolvePythonw(appDir);
            if (string.IsNullOrEmpty(pythonw) || !File.Exists(pythonw))
            {
                MessageBox.Show(
                    "未检测到可用的 Python 3.10+ 运行环境（pythonw.exe）。\n\n" +
                    "请执行以下任一操作：\n" +
                    "1. 下载免 Python 的 Setup.exe 并安装（推荐）：\n" +
                    "    https://github.com/QTH1225/WordTeX/releases/latest\n" +
                    "2. 或安装 Python 3.12（勾选 Add to PATH）后重新运行 WordTeX 安装程序。",
                    "WordTeX 运行环境提示",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning);
                return 2;
            }

            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = pythonw,
                    Arguments = "\"" + entryPyw + "\"",
                    WorkingDirectory = appDir,
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                ApplyPythonEnv(psi, appDir, pythonw);

                using (var proc = Process.Start(psi))
                {
                    if (proc == null)
                        throw new InvalidOperationException("无法创建 Python 进程。");

                    // Catch immediate startup crashes (missing PyQt5 / DLL load error / Python < 3.10)
                    // without attaching a blocking stderr pipe to a long-lived tray process.
                    if (proc.WaitForExit(1500) && proc.ExitCode != 0)
                    {
                        string diag = ProbeStartupFailure(appDir, pythonw, proc.ExitCode);
                        WriteLaunchLog(appDir, pythonw, proc.ExitCode, diag);
                        MessageBox.Show(
                            "WordTeX 启动失败（退出码 " + proc.ExitCode + "）。\n\n" +
                            "当前 Python：" + pythonw + "\n" +
                            diag + "\n\n" +
                            "解决方法：\n" +
                            "• 推荐改用免 Python 的 Setup.exe：https://github.com/QTH1225/WordTeX/releases/latest\n" +
                            "• 或在该环境中执行：pip install -r requirements.txt",
                            "WordTeX 启动失败",
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Error);
                        return 4;
                    }
                }
                return 0;
            }
            catch (Exception ex)
            {
                WriteLaunchLog(appDir, pythonw, -1, ex.Message);
                MessageBox.Show(
                    "启动 WordTeX 失败：\n" + ex.Message,
                    "WordTeX 启动错误",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
                return 3;
            }
        }

        private static void ApplyPythonEnv(ProcessStartInfo psi, string appDir, string pythonw)
        {
            psi.EnvironmentVariables["WORDTEX_APP_ROOT"] = appDir;
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";

            string pyDir = Path.GetDirectoryName(pythonw) ?? "";
            if (!string.IsNullOrEmpty(pyDir))
            {
                var extraPaths = new List<string> { pyDir };
                // Support Conda (`Library\bin`), venv (`..`), and `Scripts` DLL resolution
                string libBin = Path.Combine(pyDir, "Library", "bin");
                if (Directory.Exists(libBin)) extraPaths.Add(libBin);
                string scripts = Path.Combine(pyDir, "Scripts");
                if (Directory.Exists(scripts)) extraPaths.Add(scripts);
                string curPath = psi.EnvironmentVariables["PATH"] ?? Environment.GetEnvironmentVariable("PATH") ?? "";
                psi.EnvironmentVariables["PATH"] = string.Join(";", extraPaths) + ";" + curPath;
            }
        }

        private static string ProbeStartupFailure(string appDir, string pythonw, int exitCode)
        {
            string pyDir = Path.GetDirectoryName(pythonw) ?? "";
            string pyConsole = Path.Combine(pyDir, "python.exe");
            if (!File.Exists(pyConsole))
                return "请检查当前 Python 环境是否已安装 PyQt5、pywin32、lxml 与 latex2mathml（注意：Python 3.14 可能尚无预编译 PyQt5 wheel，推荐使用 Python 3.12）。";

            try
            {
                var probePsi = new ProcessStartInfo
                {
                    FileName = pyConsole,
                    Arguments = "-c \"" + DepsCheckCode + "\"",
                    WorkingDirectory = appDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true
                };
                ApplyPythonEnv(probePsi, appDir, pythonw);

                var errBuf = new StringBuilder();
                using (var p = Process.Start(probePsi))
                {
                    if (p == null) return "依赖检测未能启动。";
                    p.ErrorDataReceived += (s, e) => { if (e.Data != null && errBuf.Length < 4096) lock (errBuf) errBuf.AppendLine(e.Data); };
                    p.BeginErrorReadLine();
                    if (!p.WaitForExit(6000))
                    {
                        try { p.Kill(); } catch { }
                        return "依赖检测超时，请查看 " + Path.Combine(ResolveConfigDir(appDir), "wordtex.log") + "。";
                    }
                    p.WaitForExit();
                    if (p.ExitCode != 0)
                    {
                        string rawErr;
                        lock (errBuf) rawErr = errBuf.ToString().Trim();
                        if (rawErr.Length > 420) rawErr = rawErr.Substring(rawErr.Length - 420);
                        return "依赖检查未通过：\n" + (string.IsNullOrEmpty(rawErr) ? ("退出码 " + p.ExitCode) : rawErr);
                    }
                }
            }
            catch { }

            return "依赖包检查正常，但程序启动后退出（退出码 " + exitCode + "），请查看 " +
                Path.Combine(ResolveConfigDir(appDir), "wordtex.log") + " 获取详细堆栈。";
        }

        private static string ResolveConfigDir(string appDir)
        {
            string envDir = Environment.GetEnvironmentVariable("WORDTEX_CONFIG_DIR");
            if (!string.IsNullOrWhiteSpace(envDir))
                return envDir.Trim();
            string ptrPath = Path.Combine(appDir, "data_location.json");
            if (File.Exists(ptrPath))
            {
                try
                {
                    var ser = new JavaScriptSerializer();
                    var dict = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(ptrPath, Encoding.UTF8));
                    if (dict != null && dict.ContainsKey("data_dir"))
                    {
                        string target = Convert.ToString(dict["data_dir"]);
                        if (!string.IsNullOrWhiteSpace(target))
                        {
                            target = target.Trim();
                            return Path.IsPathRooted(target) ? target : Path.GetFullPath(Path.Combine(appDir, target));
                        }
                    }
                }
                catch { }
            }
            return Path.Combine(appDir, "config");
        }

        private static void WriteLaunchLog(string appDir, string pythonw, int exitCode, string detail)
        {
            string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") +
                " [ERROR] Launcher: pythonw=" + pythonw + " exit=" + exitCode +
                Environment.NewLine + detail + Environment.NewLine + Environment.NewLine;
            string defaultCfg = Path.Combine(appDir, "config");
            string cfgDir = ResolveConfigDir(appDir);
            bool isCustom = true;
            bool cfgUsable = false;
            try
            {
                string fullCfg = Path.GetFullPath(cfgDir).TrimEnd('\\');
                string fullDefault = Path.GetFullPath(defaultCfg).TrimEnd('\\');
                isCustom = !string.Equals(fullCfg, fullDefault, StringComparison.OrdinalIgnoreCase);
                cfgUsable = !isCustom || Directory.Exists(cfgDir);
            }
            catch { }

            var targets = new List<string>();
            if (cfgUsable)
                targets.Add(cfgDir);
            string localState = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "WordTeX");
            if (!string.IsNullOrWhiteSpace(localState))
                targets.Add(localState);

            foreach (string dir in targets)
            {
                try
                {
                    Directory.CreateDirectory(dir);
                    string logPath = Path.Combine(dir, "wordtex_launch.log");
                    File.AppendAllText(logPath, line, new UTF8Encoding(false));
                    return;
                }
                catch { }
            }
        }

        private static int ParsePython3Minor(string folderName)
        {
            if (string.IsNullOrEmpty(folderName)
                || !folderName.StartsWith("Python3", StringComparison.OrdinalIgnoreCase))
                return -1;
            int idx = "Python3".Length;
            int end = idx;
            while (end < folderName.Length && folderName[end] >= '0' && folderName[end] <= '9')
                end++;
            int minor;
            if (end > idx && int.TryParse(folderName.Substring(idx, end - idx), out minor))
                return minor;
            return -1;
        }

        private static bool IsStoreStub(string exePath)
        {
            return string.IsNullOrEmpty(exePath)
                || exePath.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) >= 0;
        }

        private static string ResolvePythonw(string appDir)
        {
            // 0. Prefer embedded standalone runtime (`runtime\pythonw.exe`) or dedicated venv (`runtime\Scripts\pythonw.exe`)
            foreach (string rel in new[] { @"runtime\pythonw.exe", @"runtime\Scripts\pythonw.exe" })
            {
                string bundledPyw = Path.Combine(appDir, rel);
                if (File.Exists(bundledPyw) && !IsStoreStub(bundledPyw))
                    return bundledPyw;
            }

            // 1. Check runtime.json written by installer
            string runtimeJson = Path.Combine(appDir, "runtime.json");
            if (File.Exists(runtimeJson))
            {
                try
                {
                    var ser = new JavaScriptSerializer();
                    var dict = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(runtimeJson, Encoding.UTF8));
                    if (dict != null && dict.ContainsKey("pythonw"))
                    {
                        string cand = Convert.ToString(dict["pythonw"]);
                        if (!string.IsNullOrEmpty(cand) && File.Exists(cand) && !IsStoreStub(cand))
                            return cand;
                    }
                }
                catch { }
            }

            // 2. Search PATH and common Python / Conda directories (skipping Microsoft Store 0-byte stubs)
            var candidates = new List<string>();
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string seg in pathEnv.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                try
                {
                    string p = Path.Combine(seg.Trim(), "pythonw.exe");
                    if (File.Exists(p) && !IsStoreStub(p)) candidates.Add(p);
                }
                catch { }
            }

            string localPrograms = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Python");
            if (Directory.Exists(localPrograms))
            {
                try
                {
                    var pyDirs = new List<Tuple<int, string>>();
                    foreach (string sub in Directory.GetDirectories(localPrograms, "Python3*"))
                    {
                        int minor = ParsePython3Minor(Path.GetFileName(sub));
                        if (minor < 10) continue;
                        string p = Path.Combine(sub, "pythonw.exe");
                        if (File.Exists(p) && !IsStoreStub(p)) pyDirs.Add(Tuple.Create(minor, p));
                    }
                    pyDirs.Sort((a, b) => b.Item1.CompareTo(a.Item1));
                    foreach (var item in pyDirs) candidates.Add(item.Item2);
                }
                catch { }
            }

            // Registered interpreters, including Anaconda (PEP 514). Fixed folders such as C:\Anaconda3 are not
            // searched: any user of the PC could create them and put a program there.
            foreach (var hive in new[] { RegistryHive.CurrentUser, RegistryHive.LocalMachine })
            {
                foreach (var view in new[] { RegistryView.Registry64, RegistryView.Registry32 })
                {
                    try
                    {
                        using (var baseKey = RegistryKey.OpenBaseKey(hive, view))
                        using (var root = baseKey.OpenSubKey(@"Software\Python"))
                        {
                            if (root == null) continue;
                            foreach (string company in root.GetSubKeyNames())
                            {
                                try
                                {
                                    using (var tags = root.OpenSubKey(company))
                                    {
                                        if (tags == null) continue;
                                        foreach (string tag in tags.GetSubKeyNames())
                                        {
                                            try
                                            {
                                                using (var path = tags.OpenSubKey(tag + @"\InstallPath"))
                                                {
                                                    string dir = path == null ? "" : Convert.ToString(path.GetValue("")).Trim();
                                                    if (dir.Length > 0) candidates.Add(Path.Combine(dir, "pythonw.exe"));
                                                }
                                            }
                                            catch { }
                                        }
                                    }
                                }
                                catch { }
                            }
                        }
                    }
                    catch { }
                }
            }

            foreach (string cand in candidates)
            {
                if (File.Exists(cand) && !IsStoreStub(cand)) return cand;
            }
            return null;
        }
    }
}
