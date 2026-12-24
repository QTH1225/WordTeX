using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("WordTeX 安装与维护向导")]
[assembly: AssemblyDescription("WordTeX 安装、卸载与配置迁移程序")]
[assembly: AssemblyProduct("WordTeX")]
[assembly: AssemblyCopyright("Copyright (C) 2026 WordTeX")]
// Setup.exe usually runs from the downloads folder: never load a DLL lying next to it
[assembly: DefaultDllImportSearchPaths(DllImportSearchPath.System32)]

namespace WordTeXSetup
{
    internal static class DwmTheme
    {
        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        internal static bool IsSystemDark()
        {
            try
            {
                using (var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"))
                {
                    if (key != null)
                    {
                        object val = key.GetValue("AppsUseLightTheme");
                        if (val != null) return Convert.ToInt32(val) == 0;
                    }
                }
            }
            catch { }
            return false;
        }

        internal static void ApplyWindowFrame(Form form, bool dark)
        {
            try
            {
                int useDark = dark ? 1 : 0;
                DwmSetWindowAttribute(form.Handle, 20, ref useDark, sizeof(int));
                int round = 2; // DWMWCP_ROUND
                DwmSetWindowAttribute(form.Handle, 33, ref round, sizeof(int));
            }
            catch { }
        }
    }

    internal static class SetupCore
    {
        internal const string AppName = "WordTeX";
        internal const string UnknownVersion = "unknown";
        internal const string RegAppKey = @"Software\WordTeX";
        internal const string RegUninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\WordTeX";
        internal const string RegRunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        internal const string RegFontsKey = @"Software\Microsoft\Windows NT\CurrentVersion\Fonts";

        // By full path: a bare name would first be looked up next to Setup.exe
        private static readonly string PowerShellExe =
            Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");

        [DllImport("kernel32.dll")]
        private static extern bool SetDefaultDllDirectories(uint flags);

        /// <summary>The same rule as the assembly attribute, for DLLs that Windows Forms loads by name.</summary>
        internal static void UseSystemDllsOnly()
        {
            try { SetDefaultDllDirectories(0x800); } // LOAD_LIBRARY_SEARCH_SYSTEM32
            catch (EntryPointNotFoundException) { } // Windows 7 without KB2533623
        }

        [DllImport("gdi32.dll", CharSet = CharSet.Unicode)]
        private static extern int AddFontResourceW(string lpFileName);

        [DllImport("user32.dll", CharSet = CharSet.Auto)]
        private static extern IntPtr SendMessageTimeout(
            IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam, uint fuFlags, uint uTimeout, out IntPtr lpdwResult);

        internal static void InstallBundledMathFonts(string fullInstall, Action<string> log)
        {
            var bundled = new[]
            {
                new { File = "latinmodern-math.otf", RegName = "Latin Modern Math (OpenType)", Label = "Latin Modern Math" },
                new { File = "STIXTwoMath-Regular.otf", RegName = "STIX Two Math Regular (OpenType)", Label = "STIX Two Math" }
            };

            string sysFonts = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "Fonts");
            string userFonts = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Microsoft", "Windows", "Fonts");

            foreach (var item in bundled)
            {
                string srcFont = Path.Combine(fullInstall, "wordtex", "assets", "fonts", item.File);
                if (!File.Exists(srcFont)) continue;

                try
                {
                    if (File.Exists(Path.Combine(sysFonts, item.File)))
                    {
                        log("已检测到系统数学字体：" + item.Label);
                        continue;
                    }

                    Directory.CreateDirectory(userFonts);
                    string dstFont = Path.Combine(userFonts, item.File);
                    if (!File.Exists(dstFont) || new FileInfo(dstFont).Length != new FileInfo(srcFont).Length)
                    {
                        File.Copy(srcFont, dstFont, true);
                    }

                    using (var fKey = Registry.CurrentUser.CreateSubKey(RegFontsKey))
                    {
                        if (fKey != null)
                        {
                            fKey.SetValue(item.RegName, dstFont, RegistryValueKind.String);
                        }
                    }

                    try
                    {
                        AddFontResourceW(dstFont);
                        IntPtr res;
                        // HWND_BROADCAST = 0xFFFF, WM_FONTCHANGE = 0x001D, SMTO_ABORTIFHUNG = 0x0002
                        SendMessageTimeout(new IntPtr(0xFFFF), 0x001D, IntPtr.Zero, IntPtr.Zero, 0x0002, 250, out res);
                    }
                    catch { }

                    log("已配置开源数学字体：" + item.Label + "（免管理员权限，Word 即刻可用）");
                }
                catch (Exception ex)
                {
                    log("提示：自动配置字体 " + item.Label + " 时跳过：" + ex.Message);
                }
            }
        }

        internal static string GetDefaultInstallDir()
        {
            string existing = GetRecordedInstallDir();
            if (!string.IsNullOrEmpty(existing)) return existing;
            string localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(localApp, "Programs", "WordTeX");
        }

        internal static string GetRecordedInstallDir()
        {
            try
            {
                using (var key = Registry.CurrentUser.OpenSubKey(RegAppKey))
                {
                    if (key != null)
                    {
                        string val = Convert.ToString(key.GetValue("InstallDir", "")).Trim();
                        if (!string.IsNullOrEmpty(val)) return val;
                    }
                }
            }
            catch { }
            return null;
        }

        /// <summary>The registered install when it is a different, unrelated directory that still exists.</summary>
        internal static string FindPreviousInstall(string target)
        {
            string prev = GetRecordedInstallDir();
            if (prev == null || !Directory.Exists(prev) || InstallFiles.SamePath(prev, target)) return null;
            if (InstallFiles.IsInside(target, prev) || InstallFiles.IsInside(prev, target)) return null;
            return InstallFiles.ClassifyTarget(prev) == InstallTargetKind.ExistingWordTeX ? prev : null;
        }

        internal static bool HasExistingConfig(string targetInstallDir)
        {
            if (string.IsNullOrWhiteSpace(targetInstallDir)) return false;
            try
            {
                return InstallFiles.HasExistingConfig(targetInstallDir);
            }
            catch
            {
                return false;
            }
        }

        internal static string DetectLegacyConfigSource(string targetInstallDir)
        {
            // Never pre-fill a legacy source (e.g. stale %APPDATA%) over an already configured installation
            if (HasExistingConfig(targetInstallDir))
                return "";

            string prevInstall = GetRecordedInstallDir();
            if (!string.IsNullOrEmpty(prevInstall))
            {
                try
                {
                    if (!InstallFiles.SamePath(prevInstall, targetInstallDir))
                    {
                        string prevCfg = InstallFiles.FindConfigDir(prevInstall);
                        if (prevCfg != null) return prevCfg;
                    }
                }
                catch { }
            }

            string appDataCfg = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "WordTeX");
            if (File.Exists(Path.Combine(appDataCfg, "config.json")))
                return appDataCfg;

            return "";
        }

        /// <summary>Stop the WordTeX installed in <paramref name="installDir"/>; other copies keep running.</summary>
        internal static void StopRunningWordTeX(string installDir, Action<string> log)
        {
            try
            {
                foreach (var proc in Process.GetProcessesByName("WordTeX"))
                {
                    try
                    {
                        if (!InstallFiles.IsRunningFrom(installDir, "WordTeX.exe", proc.MainModule.FileName, null)) continue;
                        log("正在停止后台运行的 WordTeX.exe ...");
                        proc.Kill();
                        proc.WaitForExit(2000);
                    }
                    catch { }
                }

                foreach (string line in ListPythonProcesses())
                {
                    try
                    {
                        string[] f = line.Split(new[] { '\t' }, 4);
                        if (f.Length < 4 || !InstallFiles.IsRunningFrom(installDir, f[1], f[2], f[3])) continue;
                        using (var proc = Process.GetProcessById(int.Parse(f[0])))
                        {
                            proc.Kill();
                            proc.WaitForExit(2000);
                        }
                    }
                    catch { }
                }
            }
            catch { }
        }

        /// <summary>Id, name, path and command line of each python.exe and pythonw.exe, separated by tabs.</summary>
        private static List<string> ListPythonProcesses()
        {
            var lines = new List<string>();
            var psi = new ProcessStartInfo
            {
                FileName = PowerShellExe,
                Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command \"" +
                    "[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false); " +
                    "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe' } | ForEach-Object { " +
                    "(@($_.ProcessId, $_.Name, $_.ExecutablePath, $_.CommandLine) | ForEach-Object { [string]$_ -replace '[\\r\\n\\t]', ' ' }) -join [char]9 }\"",
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                StandardOutputEncoding = Encoding.UTF8
            };
            using (var p = Process.Start(psi))
            {
                p.OutputDataReceived += (s, e) => { if (e.Data != null) lock (lines) lines.Add(e.Data); };
                p.BeginOutputReadLine();
                if (p.WaitForExit(15000)) p.WaitForExit(); // the second call waits for the rest of the output
                else p.Kill();
            }
            lock (lines) return lines.ToList();
        }

        /// <summary>Whether an install should start with Windows: installing again keeps what the user chose.</summary>
        internal static bool DefaultAutostart()
        {
            try
            {
                string dir = GetRecordedInstallDir();
                if (dir == null || InstallFiles.ClassifyTarget(dir) != InstallTargetKind.ExistingWordTeX) return true;
                using (var runKey = Registry.CurrentUser.OpenSubKey(RegRunKey))
                    return runKey != null && Convert.ToString(runKey.GetValue(AppName, "")).Length > 0;
            }
            catch { return true; }
        }

        /// <summary>
        /// Interpreters registered by python.org, Anaconda and others (PEP 514). Fixed folders such as
        /// C:\Anaconda3 are not searched: any user of the PC could create them and put a program there.
        /// </summary>
        private static IEnumerable<string> RegisteredPythons()
        {
            var found = new List<string>();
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
                                using (var tags = root.OpenSubKey(company))
                                    foreach (string tag in tags.GetSubKeyNames())
                                        using (var path = tags.OpenSubKey(tag + @"\InstallPath"))
                                        {
                                            string dir = path == null ? "" : Convert.ToString(path.GetValue("")).Trim();
                                            if (dir.Length > 0) found.Add(Path.Combine(dir, "python.exe"));
                                        }
                        }
                    }
                    catch { }
                }
            }
            return found;
        }

        internal static string FindPythonExe()
        {
            var candidates = new List<string>();
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string seg in pathEnv.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                try
                {
                    string p = Path.Combine(seg.Trim(), "python.exe");
                    if (File.Exists(p) && p.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) < 0)
                        candidates.Add(p);
                }
                catch { }
            }

            string localPrograms = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Python");
            if (Directory.Exists(localPrograms))
            {
                try
                {
                    foreach (string sub in Directory.GetDirectories(localPrograms, "Python3*").OrderByDescending(x => x))
                    {
                        string p = Path.Combine(sub, "python.exe");
                        if (File.Exists(p)) candidates.Add(p);
                    }
                }
                catch { }
            }

            candidates.AddRange(RegisteredPythons().Where(p => File.Exists(p) && p.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) < 0));

            var ranked = new List<Tuple<int, string>>();
            foreach (string py in candidates.Distinct(StringComparer.OrdinalIgnoreCase))
            {
                int minor = ProbePythonMinorVersion(py);
                if (minor < 10) continue;
                // Strongly prefer Python 3.10-3.13 (official PyQt5 prebuilt wheels) over 3.14+
                int rank;
                if (minor == 12) rank = 0;
                else if (minor == 13) rank = 1;
                else if (minor == 11) rank = 2;
                else if (minor == 10) rank = 3;
                else rank = 10 + minor;
                ranked.Add(Tuple.Create(rank, py));
            }
            return ranked.OrderBy(item => item.Item1).Select(item => item.Item2).FirstOrDefault();
        }

        private static int ProbePythonMinorVersion(string pyExe)
        {
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = pyExe,
                    Arguments = "-c \"import sys; print(sys.version_info[1] if sys.version_info[0] == 3 else -1)\"",
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true
                };
                using (var p = Process.Start(psi))
                {
                    if (p == null) return -1;
                    string outTxt = p.StandardOutput.ReadToEnd();
                    if (!p.WaitForExit(4000)) { try { p.Kill(); } catch { } return -1; }
                    int minor;
                    if (p.ExitCode == 0 && int.TryParse((outTxt ?? "").Trim(), out minor))
                        return minor;
                }
            }
            catch { }
            return -1;
        }

        private static void ExtractToFileWithRetry(ZipArchiveEntry ze, string destFile)
        {
            for (int attempt = 0; attempt < 5; attempt++)
            {
                try
                {
                    ze.ExtractToFile(destFile, true);
                    return;
                }
                catch (IOException)
                {
                    if (attempt >= 4) throw;
                    System.Threading.Thread.Sleep(200);
                }
                catch (UnauthorizedAccessException)
                {
                    if (attempt >= 4) throw;
                    System.Threading.Thread.Sleep(200);
                }
            }
        }

        private static bool HasRequiredDeps(string pyExe)
        {
            try
            {
                string pyDir = Path.GetDirectoryName(pyExe) ?? "";
                var checkPsi = new ProcessStartInfo
                {
                    FileName = pyExe,
                    Arguments = "-c \"import PyQt5.QtWidgets, PyQt5.QtNetwork, win32com.client, lxml.etree, latex2mathml\"",
                    WorkingDirectory = !string.IsNullOrEmpty(pyDir) ? pyDir : Environment.CurrentDirectory,
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                checkPsi.EnvironmentVariables["PYTHONUTF8"] = "1";
                // The check runs in the staging directory; bytecode written there would record that path
                checkPsi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
                if (!string.IsNullOrEmpty(pyDir))
                {
                    var extra = new List<string> { pyDir };
                    string libBin = Path.Combine(pyDir, "Library", "bin");
                    if (Directory.Exists(libBin)) extra.Add(libBin);
                    string curPath = checkPsi.EnvironmentVariables["PATH"] ?? Environment.GetEnvironmentVariable("PATH") ?? "";
                    checkPsi.EnvironmentVariables["PATH"] = string.Join(";", extra) + ";" + curPath;
                }
                using (var p = Process.Start(checkPsi))
                {
                    if (p == null) return false;
                    // Allow generous time for cold-start Windows Defender scans of newly extracted DLLs/PYDs
                    if (!p.WaitForExit(25000)) { try { p.Kill(); } catch { } return false; }
                    return p.ExitCode == 0;
                }
            }
            catch
            {
                return false;
            }
        }

        private static string TryCreateIsolatedVenv(string basePyExe, string installDir, Action<string> log)
        {
            string venvDir = Path.Combine(installDir, "runtime");
            string venvPy = Path.Combine(venvDir, "Scripts", "python.exe");
            string venvPyw = Path.Combine(venvDir, "Scripts", "pythonw.exe");
            if (File.Exists(venvPy) && File.Exists(venvPyw))
                return venvPy;

            log("正在安装目录创建独立运行环境（不改动系统 Python）：" + venvDir);
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = basePyExe,
                    Arguments = "-m venv \"" + venvDir + "\"",
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardError = true
                };
                using (var p = Process.Start(psi))
                {
                    if (p == null) return null;
                    p.StandardError.ReadToEnd();
                    if (!p.WaitForExit(60000)) { try { p.Kill(); } catch { } return null; }
                    if (p.ExitCode == 0 && File.Exists(venvPy))
                        return venvPy;
                }
            }
            catch { }
            return null;
        }

        private static bool EnsurePythonDependencies(string pyExe, string installDir, string reqFile, Action<string> log, out string finalPyExe)
        {
            finalPyExe = pyExe;
            if (HasRequiredDeps(pyExe))
            {
                log("已确认 Python 依赖包（PyQt5、pywin32、lxml、latex2mathml）就绪。");
                return true;
            }

            if (!File.Exists(reqFile)) return false;

            // Prefer creating an isolated `<InstallDir>\runtime` venv so we never fail on PEP 668
            // or pollute the user's global Python environment.
            string venvPy = TryCreateIsolatedVenv(pyExe, installDir, log);
            if (!string.IsNullOrEmpty(venvPy))
            {
                finalPyExe = venvPy;
                if (HasRequiredDeps(venvPy))
                {
                    log("已确认独立运行环境依赖就绪。");
                    return true;
                }
            }

            log("正在安装轻量运行依赖（PyQt5、pywin32、lxml、latex2mathml）...");

            string[] pipAttempts = new[]
            {
                "-m pip install --disable-pip-version-check --timeout 15 --retries 1 -r \"" + reqFile + "\" -i https://pypi.tuna.tsinghua.edu.cn/simple",
                "-m pip install --disable-pip-version-check --timeout 30 --retries 2 -r \"" + reqFile + "\" -i https://pypi.org/simple",
            };

            string lastErr = "";
            foreach (string pipArgs in pipAttempts)
            {
                if (RunPipCommand(finalPyExe, pipArgs, out lastErr) && HasRequiredDeps(finalPyExe))
                {
                    log("Python 依赖包安装完成。");
                    return true;
                }
                log("当前源安装未成功，正在尝试备用源...");
            }
            string detail = string.IsNullOrWhiteSpace(lastErr) ? "" : ("（" + lastErr.Trim() + "）");
            log("错误：Python 依赖包安装失败，WordTeX 暂时无法启动 " + detail);
            return false;
        }

        private static bool RunPipCommand(string pyExe, string pipArgs, out string errTail)
        {
            errTail = "";
            var pipPsi = new ProcessStartInfo
            {
                FileName = pyExe,
                Arguments = pipArgs,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = new UTF8Encoding(false),
                StandardErrorEncoding = new UTF8Encoding(false)
            };
            pipPsi.EnvironmentVariables["PYTHONUTF8"] = "1";
            var outBuf = new StringBuilder();
            var errBuf = new StringBuilder();
            using (var p = Process.Start(pipPsi))
            {
                if (p == null) return false;
                p.OutputDataReceived += (s, e) => { if (e.Data != null && outBuf.Length < 16384) lock (outBuf) outBuf.AppendLine(e.Data); };
                p.ErrorDataReceived += (s, e) => { if (e.Data != null && errBuf.Length < 16384) lock (errBuf) errBuf.AppendLine(e.Data); };
                p.BeginOutputReadLine();
                p.BeginErrorReadLine();
                if (!p.WaitForExit(180000))
                {
                    try { p.Kill(); } catch { }
                    errTail = "安装超时";
                    return false;
                }
                p.WaitForExit();
                if (p.ExitCode == 0) return true;
                string rawErr;
                lock (errBuf) rawErr = errBuf.ToString();
                if (rawErr.Length > 240) rawErr = rawErr.Substring(rawErr.Length - 240);
                errTail = rawErr.Replace('\r', ' ').Replace('\n', ' ');
                return false;
            }
        }

        internal static PayloadManifest LoadEmbeddedManifest()
        {
            var asm = Assembly.GetExecutingAssembly();
            using (var stream = asm.GetManifestResourceStream("WordTeX.Manifest"))
            {
                if (stream == null) return null;
                using (var reader = new StreamReader(stream, Encoding.UTF8))
                {
                    var ser = new JavaScriptSerializer();
                    return ser.Deserialize<PayloadManifest>(reader.ReadToEnd());
                }
            }
        }

        /// <summary>Unpack the embedded payload into <paramref name="stage"/> and verify every file.</summary>
        private static void ExtractPayload(PayloadManifest manifest, string stage, Action<int, string> report)
        {
            var pending = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (var e in manifest.Files) pending[e.Path.Replace('\\', '/')] = e.Sha256;

            using (var zipStream = Assembly.GetExecutingAssembly().GetManifestResourceStream("WordTeX.Payload.zip"))
            {
                if (zipStream == null) throw new InvalidOperationException("安装包不完整：缺少程序文件，请重新下载。");
                using (var archive = new ZipArchive(zipStream, ZipArchiveMode.Read))
                {
                    int total = pending.Count;
                    int done = 0;
                    int lastPct = -1;
                    foreach (var ze in archive.Entries)
                    {
                        if (string.IsNullOrEmpty(ze.Name)) continue; // directory entry
                        string rel = ze.FullName.Replace('\\', '/');
                        string expected;
                        if (!pending.TryGetValue(rel, out expected))
                            throw new InvalidOperationException("安装包包含清单外的文件：" + rel);
                        string dest = InstallFiles.ResolveUnder(stage, rel);
                        Directory.CreateDirectory(Path.GetDirectoryName(dest));
                        ExtractToFileWithRetry(ze, dest);
                        if (!string.Equals(InstallFiles.Sha256Hex(dest), expected, StringComparison.OrdinalIgnoreCase))
                            throw new InvalidOperationException("程序文件完整性校验失败：" + rel);
                        pending.Remove(rel);
                        done++;
                        int pct = 5 + (int)((done * 60L) / total);
                        if (pct != lastPct || done == total)
                        {
                            lastPct = pct;
                            report(pct, "正在解压并校验程序文件（" + done + " / " + total + "）…");
                        }
                    }
                }
            }
            if (pending.Count > 0)
                throw new InvalidOperationException("安装包缺少文件：" + pending.Keys.First());
        }

        /// <summary>
        /// Pick and check the interpreter before anything is replaced; returns runtime.json's content
        /// with the paths valid after the switch.
        /// </summary>
        private static string PrepareRuntime(string fullInstall, string stage, Action<string> log)
        {
            string python;
            string pythonw;
            if (File.Exists(Path.Combine(stage, "runtime", "pythonw.exe")))
            {
                string runtime = Path.Combine(fullInstall, "runtime");
                python = Path.Combine(runtime, "python.exe");
                pythonw = Path.Combine(runtime, "pythonw.exe");
                if (!HasRequiredDeps(Path.Combine(stage, "runtime", "python.exe")))
                    throw new InvalidOperationException(
                        "内置独立运行环境自检未通过（PyQt5、pywin32、lxml 或 latex2mathml 加载失败或超时）。\n" +
                        "可能原因：杀毒软件拦截了刚解压的 DLL/PYD 文件，或磁盘空间不足/安装包损坏。\n" +
                        "请将安装目录加入杀软白名单后重新运行安装程序（推荐使用纯英文或短路径）。");
                log("内置独立 Python 运行时自检通过。");
            }
            else
            {
                string found = new[] { @"runtime\python.exe", @"runtime\Scripts\python.exe" }
                    .Select(rel => Path.Combine(fullInstall, rel)).FirstOrDefault(File.Exists) ?? FindPythonExe();
                if (string.IsNullOrEmpty(found))
                    throw new InvalidOperationException("未检测到可用的 Python 3.10+ 环境，请改用免 Python 的 Setup.exe：https://github.com/QTH1225/WordTeX/releases/latest");
                if (!EnsurePythonDependencies(found, fullInstall, Path.Combine(stage, "requirements.txt"), log, out python))
                    throw new InvalidOperationException(
                        "Python 运行环境或依赖包（PyQt5、pywin32、lxml、latex2mathml）未能自动就绪。\n" +
                        "注意：Python 3.14 可能尚无预编译 PyQt5 wheel。\n" +
                        "请检查网络后重试、改用 Python 3.12，或直接下载免 Python 独立版安装包。");
                pythonw = Path.Combine(Path.GetDirectoryName(python) ?? "", "pythonw.exe");
                if (!File.Exists(pythonw)) pythonw = python;
                log("已绑定 Python 运行时：" + pythonw);
            }
            return new JavaScriptSerializer().Serialize(new Dictionary<string, string>
            {
                { "python", python },
                { "pythonw", pythonw }
            });
        }

        /// <summary>
        /// Install or upgrade; the caller holds the directory lock. Everything that can fail for lack of
        /// space, a bad package, or a broken runtime happens in a staging directory first; the running
        /// version is only touched by the final switch, which rolls back on error.
        /// </summary>
        internal static void PerformInstall(
            string installDir,
            string migrateFromDir,
            bool desktopShortcut,
            bool startMenuShortcut,
            bool autostart,
            Action<string> log,
            bool keepDataLocation = false,
            Action<int, string> progress = null)
        {
            Action<int, string> report = (pct, status) =>
            {
                if (progress != null)
                    progress(Math.Max(0, Math.Min(100, pct)), status);
            };
            report(3, "正在准备安装目录…");
            string fullInstall = InstallFiles.ResolveInstallTarget(installDir, false);
            string configDir = Path.Combine(fullInstall, "config");
            string previousInstall = GetRecordedInstallDir();
            log("目标安装路径：" + fullInstall);

            var manifest = LoadEmbeddedManifest();
            if (manifest == null || manifest.Files == null || manifest.Files.Count == 0)
                throw new InvalidOperationException("安装包不完整：缺少文件清单，请重新下载。");
            string version = string.IsNullOrEmpty(manifest.Version) ? UnknownVersion : manifest.Version;

            string stage = Path.Combine(fullInstall, InstallFiles.StageName);
            bool freshDir = !Directory.Exists(fullInstall);
            bool hadRuntime = true; // only known once an interrupted switch has been undone
            bool switched = false;
            try
            {
                if (File.Exists(Path.Combine(fullInstall, InstallFiles.JournalName)))
                {
                    log("检测到上次安装被中断，正在恢复原有版本…");
                    StopRunningWordTeX(fullInstall, log);
                }
                hadRuntime = InstallFiles.PrepareStage(fullInstall);
                if (InstallFiles.IsWritableByOthers(fullInstall))
                    log("提示：这台电脑的其他用户也能修改该安装目录。多人共用电脑时，建议安装到默认位置。");
                ExtractPayload(manifest, stage, report);
                log("已释放并校验程序文件共 " + manifest.Files.Count + " 项。");

                report(68, "正在自检运行环境…");
                string runtimeJson = PrepareRuntime(fullInstall, stage, log);
                File.WriteAllText(Path.Combine(stage, "runtime.json"), runtimeJson, new UTF8Encoding(false));
                File.WriteAllText(
                    Path.Combine(stage, InstallFiles.ManifestName),
                    new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(manifest),
                    new UTF8Encoding(false));

                report(80, "正在停止旧版后台进程并替换程序文件…");
                StopRunningWordTeX(fullInstall, log);
                // Only one WordTeX runs at a time: the install being replaced would keep the new one from starting
                if (previousInstall != null && !InstallFiles.SamePath(previousInstall, fullInstall))
                    StopRunningWordTeX(previousInstall, log);
                InstallFiles.SwitchToStage(fullInstall, log);
                switched = true;
            }
            finally
            {
                // While a journal exists the stage is still needed to finish the rollback
                if (!switched && !File.Exists(Path.Combine(fullInstall, InstallFiles.JournalName)))
                {
                    InstallFiles.DeleteTree(stage);
                    if (!hadRuntime) InstallFiles.DeleteTree(Path.Combine(fullInstall, "runtime"));
                    if (freshDir) InstallFiles.TryRemoveEmptyDir(fullInstall);
                }
            }
            Directory.CreateDirectory(configDir);

            // Before the new location is registered: a repeated attempt must still find the previous install
            if (!string.IsNullOrWhiteSpace(migrateFromDir))
            {
                try
                {
                    InstallFiles.CarryOverConfig(fullInstall, migrateFromDir.Trim(), previousInstall, keepDataLocation, log);
                }
                catch (Exception ex)
                {
                    throw new InvalidOperationException("程序文件已就位，但迁移旧配置失败（旧配置未改动），请重试：" + ex.Message, ex);
                }
            }

            // Silently install bundled OpenType TeX math font (Latin Modern Math) per-user
            report(90, "正在配置 Latin Modern Math 开源数学字体…");
            InstallBundledMathFonts(fullInstall, log);

            string launcherExe = Path.Combine(fullInstall, "WordTeX.exe");
            string uninstExe = Path.Combine(fullInstall, "Uninstall.exe");
            report(93, "正在创建快捷方式与系统集成…");
            string iconPath = Path.Combine(fullInstall, "docs", "assets", "wordtex-logo.ico");
            if (!File.Exists(iconPath)) iconPath = launcherExe;

            if (desktopShortcut)
            {
                string deskLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "WordTeX.lnk");
                CreateShortcut(deskLnk, launcherExe, fullInstall, iconPath, "WordTeX — Word LaTeX 公式输入助手", log);
            }

            if (startMenuShortcut)
            {
                string programsDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "WordTeX");
                Directory.CreateDirectory(programsDir);
                CreateShortcut(Path.Combine(programsDir, "WordTeX.lnk"), launcherExe, fullInstall, iconPath, "WordTeX — Word LaTeX 公式输入助手", log);
                CreateShortcut(Path.Combine(programsDir, "卸载 WordTeX.lnk"), uninstExe, fullInstall, uninstExe, "卸载 WordTeX", log);
            }

            // Write HKCU registry (zero admin rights required)
            using (var appKey = Registry.CurrentUser.CreateSubKey(RegAppKey))
            {
                if (appKey != null)
                {
                    appKey.SetValue("InstallDir", fullInstall, RegistryValueKind.String);
                    appKey.SetValue("ConfigDir", configDir, RegistryValueKind.String);
                    appKey.SetValue("Version", version, RegistryValueKind.String);
                }
            }

            using (var uKey = Registry.CurrentUser.CreateSubKey(RegUninstallKey))
            {
                if (uKey != null)
                {
                    uKey.SetValue("DisplayName", "WordTeX", RegistryValueKind.String);
                    uKey.SetValue("DisplayVersion", version, RegistryValueKind.String);
                    uKey.SetValue("Publisher", "WordTeX", RegistryValueKind.String);
                    uKey.SetValue("InstallLocation", fullInstall, RegistryValueKind.String);
                    uKey.SetValue("DisplayIcon", launcherExe, RegistryValueKind.String);
                    uKey.SetValue("UninstallString", "\"" + uninstExe + "\" --uninstall", RegistryValueKind.String);
                    uKey.SetValue("QuietUninstallString", "\"" + uninstExe + "\" --uninstall --silent", RegistryValueKind.String);
                    uKey.SetValue("NoModify", 1, RegistryValueKind.DWord);
                    uKey.SetValue("NoRepair", 1, RegistryValueKind.DWord);
                }
            }

            using (var runKey = Registry.CurrentUser.CreateSubKey(RegRunKey))
            {
                if (runKey != null)
                {
                    if (autostart)
                        runKey.SetValue(AppName, "\"" + launcherExe + "\"", RegistryValueKind.String);
                    else
                        runKey.DeleteValue(AppName, false);
                }
            }

            report(100, "安装完成！");
            log("安装完成！");
        }

        internal static void StartLauncher(string installDir)
        {
            string launcherExe = Path.Combine(installDir, "WordTeX.exe");
            if (!File.Exists(launcherExe)) return;
            Process.Start(new ProcessStartInfo
            {
                FileName = launcherExe,
                WorkingDirectory = installDir,
                UseShellExecute = false
            });
        }

        internal static string StateDir()
        {
            string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (string.IsNullOrWhiteSpace(local))
                local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(local, "WordTeX");
        }

        /// <summary>
        /// Silent runs have no window, so everything goes to setup.log. Every run replaces it, except one
        /// that finds another installer at work: that one may be writing the file.
        /// </summary>
        internal static Action<string> OpenSilentLog(string logPath, bool append)
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(logPath));
                if (!append) File.WriteAllText(logPath, "", new UTF8Encoding(false));
            }
            catch { }
            return line =>
            {
                Console.WriteLine(line);
                try
                {
                    File.AppendAllText(logPath,
                        DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + line + Environment.NewLine, new UTF8Encoding(false));
                }
                catch { }
            };
        }

        internal static int RunSilentInstall(
            string installDir, string migrateFrom, bool shortcuts, bool autostart, bool launch, bool keepDataLocation)
        {
            string logPath = Path.Combine(StateDir(), "setup.log");
            var manifest = LoadEmbeddedManifest();
            string version = manifest != null && !string.IsNullOrEmpty(manifest.Version) ? manifest.Version : UnknownVersion;
            string target = !string.IsNullOrEmpty(installDir) ? installDir : GetDefaultInstallDir();
            string error = null;
            bool wasInstalled = false;
            Action<string> log;
            IDisposable dirLock;
            try
            {
                dirLock = InstallFiles.AcquireLock(target, InstallFiles.SilentLockWaitMs);
            }
            catch (Exception ex)
            {
                // Not started again either: a running WordTeX would get in the way of the other installer
                try { InstallFiles.WriteUpgradeResult(StateDir(), false, version, ex.Message, logPath); }
                catch { }
                int code = ReportBusy(ex);
                return ex is InstallBusyException ? code : 1; // otherwise the path is invalid
            }
            using (dirLock)
            {
                log = OpenSilentLog(logPath, false);
                try
                {
                    log("静默安装 WordTeX " + version);
                    wasInstalled = InstallFiles.ClassifyTarget(InstallFiles.NormalizeDir(target)) == InstallTargetKind.ExistingWordTeX;
                    // Moving to another directory must not look like losing all settings
                    if (string.IsNullOrWhiteSpace(migrateFrom)) migrateFrom = DetectLegacyConfigSource(target);
                    PerformInstall(target, migrateFrom, shortcuts, shortcuts, autostart, log, keepDataLocation);
                }
                catch (Exception ex)
                {
                    error = ex.Message;
                    log("错误：" + ex);
                    Console.Error.WriteLine(ex.Message);
                }

                // The relaunched application reads and deletes this file, so it has to be complete first
                try
                {
                    InstallFiles.WriteUpgradeResult(StateDir(), error == null, version, error ?? "升级完成", logPath);
                }
                catch (Exception ex) { log("无法写入升级结果：" + ex.Message); }
            }

            // A new copy that failed to take over the configuration would start by writing a default one
            if (launch && (error == null || wasInstalled))
            {
                try
                {
                    string dir = InstallFiles.NormalizeDir(target);
                    if (InstallFiles.ClassifyTarget(dir) == InstallTargetKind.ExistingWordTeX) StartLauncher(dir);
                }
                catch (Exception ex) { log("启动 WordTeX 失败：" + ex.Message); }
            }
            return error == null ? 0 : 1;
        }

        /// <summary>Log that a silent run gave up because the directory is locked; returns its exit code.</summary>
        internal static int ReportBusy(Exception ex)
        {
            OpenSilentLog(Path.Combine(StateDir(), "setup.log"), true)("错误：" + ex.Message);
            Console.Error.WriteLine(ex.Message);
            return InstallFiles.ExitBusy;
        }

        /// <summary>
        /// The uninstaller acts on the copy it sits in; the registry only decides when it runs from
        /// elsewhere (e.g. a downloaded Setup.exe with --uninstall).
        /// </summary>
        internal static string GetUninstallTarget()
        {
            string selfDir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location) ?? "";
            if (selfDir.Length > 0 && InstallFiles.HasMarker(selfDir)) return selfDir;
            return GetRecordedInstallDir() ?? selfDir;
        }

        private static void RemoveShortcut(string lnkPath, string installDir, bool registered)
        {
            try
            {
                if (!File.Exists(lnkPath)) return;
                string target = null;
                try { target = ShellShortcut.GetTarget(lnkPath); }
                catch { }
                bool ours = string.IsNullOrEmpty(target) ? registered : InstallFiles.IsInside(target, installDir);
                if (ours) File.Delete(lnkPath);
            }
            catch { }
        }

        internal static void PerformUninstall(
            string installDir,
            bool purgeConfig,
            string backupConfigToDir,
            Action<string> log,
            int lockWaitMs)
        {
            string fullInstall = InstallFiles.NormalizeDir(
                !string.IsNullOrWhiteSpace(installDir) ? installDir : GetUninstallTarget());
            using (InstallFiles.AcquireLock(fullInstall, lockWaitMs))
                UninstallLocked(fullInstall, purgeConfig, backupConfigToDir, log);
        }

        // Uninstall.exe stays locked for as long as its window is open. By then WordTeX may have been
        // installed there again, and the file belongs to that copy.
        internal const string SelfDeleteCommand =
            "Wait-Process -Id $env:WTX_SELF_PID -ErrorAction SilentlyContinue; " +
            "for ($i = 0; $i -lt 30 -and (Test-Path -LiteralPath $env:WTX_SELF_EXE); $i++) { " +
            "Start-Sleep -Milliseconds 500; " +
            "if (Test-Path -LiteralPath $env:WTX_MANIFEST) { exit }; " +
            "Remove-Item -LiteralPath $env:WTX_SELF_EXE -Force -ErrorAction SilentlyContinue }; " +
            "if ((Test-Path -LiteralPath $env:WTX_INSTALL_DIR) -and -not (Get-ChildItem -LiteralPath $env:WTX_INSTALL_DIR -Force -ErrorAction SilentlyContinue)) { Remove-Item -LiteralPath $env:WTX_INSTALL_DIR -Force -ErrorAction SilentlyContinue }";

        private static void UninstallLocked(string fullInstall, bool purgeConfig, string backupConfigToDir, Action<string> log)
        {
            string recorded = GetRecordedInstallDir();
            bool registered = recorded == null || InstallFiles.SamePath(recorded, fullInstall);

            log("正在准备卸载 WordTeX：" + fullInstall);
            StopRunningWordTeX(fullInstall, log);

            if (!string.IsNullOrWhiteSpace(backupConfigToDir))
                InstallFiles.BackupConfig(fullInstall, backupConfigToDir, log);

            // Files first: when something is locked, the "Apps" entry stays so the user can try again
            string selfExe = Path.GetFullPath(Assembly.GetExecutingAssembly().Location);
            bool deleteSelf = InstallFiles.IsInside(selfExe, fullInstall)
                && InstallFiles.HasMarker(fullInstall) && !InstallFiles.IsSourceRepository(fullInstall);
            var failed = InstallFiles.RemoveProgramFiles(fullInstall, purgeConfig, selfExe, log);
            if (failed.Count > 0)
                throw new InvalidOperationException(
                    "有 " + failed.Count + " 个文件被占用，未能删除（例如 " + failed[0] + "）。请关闭占用它的程序后重新卸载。");

            string programs = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "WordTeX");
            RemoveShortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "WordTeX.lnk"), fullInstall, registered);
            RemoveShortcut(Path.Combine(programs, "WordTeX.lnk"), fullInstall, registered);
            RemoveShortcut(Path.Combine(programs, "卸载 WordTeX.lnk"), fullInstall, registered);
            InstallFiles.TryRemoveEmptyDir(programs);

            // Another registered copy keeps its own autostart and "Apps" entry
            using (var runKey = Registry.CurrentUser.OpenSubKey(RegRunKey, true))
            {
                string cmd = runKey == null ? "" : Convert.ToString(runKey.GetValue(AppName, ""));
                if (cmd.Length > 0 && (registered || cmd.IndexOf(fullInstall + "\\", StringComparison.OrdinalIgnoreCase) >= 0))
                    runKey.DeleteValue(AppName, false);
            }
            if (registered)
            {
                Registry.CurrentUser.DeleteSubKeyTree(RegUninstallKey, false);
                Registry.CurrentUser.DeleteSubKeyTree(RegAppKey, false);
                try { InstallFiles.DeleteStateFiles(StateDir()); }
                catch { }
            }

            // Schedule deferred self-delete of Uninstall.exe via PowerShell + env vars so
            // paths with &, %, !, ^, (), spaces, or Chinese characters never break parsing.
            if (deleteSelf)
            {
                var delPsi = new ProcessStartInfo
                {
                    FileName = PowerShellExe,
                    Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -Command \"" + SelfDeleteCommand + "\"",
                    WorkingDirectory = Path.GetTempPath(),
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                delPsi.EnvironmentVariables["WTX_SELF_PID"] = Process.GetCurrentProcess().Id.ToString();
                delPsi.EnvironmentVariables["WTX_SELF_EXE"] = selfExe;
                delPsi.EnvironmentVariables["WTX_MANIFEST"] = Path.Combine(fullInstall, InstallFiles.ManifestName);
                delPsi.EnvironmentVariables["WTX_INSTALL_DIR"] = fullInstall;
                Process.Start(delPsi);
            }

            log(purgeConfig ? "WordTeX 程序与配置数据已卸载清理。" : "WordTeX 程序已卸载（配置数据已安全保留）。");
        }

        private static void CreateShortcut(
            string shortcutPath, string targetPath, string workDir, string iconPath, string desc, Action<string> log)
        {
            try
            {
                ShellShortcut.Create(shortcutPath, targetPath, workDir, iconPath, desc);
                log("已创建快捷方式：" + shortcutPath);
            }
            catch (Exception ex) { log("创建快捷方式失败：" + shortcutPath + "（" + ex.Message + "）"); }
        }
    }

    internal sealed class ThemePalette
    {
        internal bool Dark;
        internal Color Bg;
        internal Color Card;
        internal Color CardAlt;
        internal Color InputBg;
        internal Color Border;
        internal Color BorderStrong;
        internal Color Text;
        internal Color TextSecondary;
        internal Color TextMuted;
        internal Color Accent;
        internal Color AccentHover;
        internal Color AccentPressed;
        internal Color AccentText;
        internal Color Success;
        internal Color Danger;
        internal Color DangerHover;
        internal Color Warning;

        internal static ThemePalette Create(bool dark)
        {
            if (dark)
            {
                return new ThemePalette
                {
                    Dark = true,
                    Bg = Color.FromArgb(31, 31, 31),
                    Card = Color.FromArgb(40, 40, 40),
                    CardAlt = Color.FromArgb(48, 48, 48),
                    InputBg = Color.FromArgb(26, 26, 26),
                    Border = Color.FromArgb(56, 56, 56),
                    BorderStrong = Color.FromArgb(74, 74, 74),
                    Text = Color.FromArgb(240, 240, 240),
                    TextSecondary = Color.FromArgb(172, 172, 172),
                    TextMuted = Color.FromArgb(128, 128, 128),
                    Accent = Color.FromArgb(238, 238, 238),
                    AccentHover = Color.FromArgb(255, 255, 255),
                    AccentPressed = Color.FromArgb(208, 208, 208),
                    AccentText = Color.FromArgb(22, 22, 22),
                    Success = Color.FromArgb(22, 163, 74),
                    Danger = Color.FromArgb(200, 62, 62),
                    DangerHover = Color.FromArgb(220, 74, 74),
                    Warning = Color.FromArgb(217, 155, 38)
                };
            }
            return new ThemePalette
            {
                Dark = false,
                Bg = Color.FromArgb(247, 247, 247),
                Card = Color.White,
                CardAlt = Color.FromArgb(238, 238, 238),
                InputBg = Color.White,
                Border = Color.FromArgb(226, 226, 226),
                BorderStrong = Color.FromArgb(200, 200, 200),
                Text = Color.FromArgb(24, 24, 24),
                TextSecondary = Color.FromArgb(88, 88, 88),
                TextMuted = Color.FromArgb(132, 132, 132),
                Accent = Color.FromArgb(26, 26, 26),
                AccentHover = Color.FromArgb(52, 52, 52),
                AccentPressed = Color.FromArgb(0, 0, 0),
                AccentText = Color.White,
                Success = Color.FromArgb(22, 140, 68),
                Danger = Color.FromArgb(185, 48, 48),
                DangerHover = Color.FromArgb(160, 38, 38),
                Warning = Color.FromArgb(190, 110, 10)
            };
        }
    }

    internal static class GfxUtil
    {
        [DllImport("uxtheme.dll", CharSet = CharSet.Unicode)]
        internal static extern int SetWindowTheme(IntPtr hWnd, string pszSubAppName, string pszSubIdList);

        internal static System.Drawing.Drawing2D.GraphicsPath RoundRect(RectangleF r, float radius)
        {
            var path = new System.Drawing.Drawing2D.GraphicsPath();
            float d = Math.Min(radius * 2f, Math.Min(r.Width, r.Height));
            if (d <= 0.5f)
            {
                path.AddRectangle(r);
                return path;
            }
            path.AddArc(r.X, r.Y, d, d, 180, 90);
            path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        internal static Font PxFont(float px, FontStyle style)
        {
            return new Font("Microsoft YaHei UI", Math.Max(8f, px), style, GraphicsUnit.Pixel);
        }

        internal static Font MonoPxFont(float px)
        {
            return new Font("Consolas", Math.Max(8f, px), FontStyle.Regular, GraphicsUnit.Pixel);
        }
    }

    internal sealed class BrandMark : Control
    {
        internal bool Dark;
        internal float ScaleFactor = 1f;

        internal BrandMark()
        {
            DoubleBuffered = true;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            e.Graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;
            var rect = new RectangleF(1f, 1f, Width - 2f, Height - 2f);
            float rad = 11f * ScaleFactor;
            using (var path = GfxUtil.RoundRect(rect, rad))
            {
                using (var br = new SolidBrush(Dark ? Color.FromArgb(240, 240, 240) : Color.FromArgb(24, 24, 24)))
                    e.Graphics.FillPath(br, path);
            }
            using (var f = new Font("Cambria Math", Math.Max(14f, Height * 0.62f), FontStyle.Bold, GraphicsUnit.Pixel))
            using (var sf = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
            using (var br = new SolidBrush(Dark ? Color.FromArgb(24, 24, 24) : Color.White))
            {
                e.Graphics.DrawString("\u2211", f, br, new RectangleF(0f, -Height * 0.03f, Width, Height), sf);
            }
        }
    }

    internal sealed class RoundedPanel : Panel
    {
        internal Color FillColor;
        internal Color BorderColor;
        internal float RadiusPx = 6f;

        internal RoundedPanel()
        {
            DoubleBuffered = true;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            var rect = new RectangleF(0.5f, 0.5f, Width - 2f, Height - 2f);
            using (var path = GfxUtil.RoundRect(rect, RadiusPx))
            {
                using (var br = new SolidBrush(FillColor))
                    e.Graphics.FillPath(br, path);
                if (BorderColor.A > 0)
                {
                    using (var pen = new Pen(BorderColor, 1f))
                        e.Graphics.DrawPath(pen, path);
                }
            }
        }
    }

    internal enum ModernBtnKind
    {
        Primary,
        Secondary,
        Ghost
    }

    internal sealed class ModernButton : Control
    {
        internal ModernBtnKind Kind = ModernBtnKind.Secondary;
        internal ThemePalette Palette;
        internal float RadiusPx = 6f;
        internal TextFormatFlags AlignFlags = TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix;
        private bool _hover;
        private bool _down;

        internal ModernButton()
        {
            DoubleBuffered = true;
            Cursor = Cursors.Hand;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.SupportsTransparentBackColor | ControlStyles.Selectable, true);
            BackColor = Color.Transparent;
        }

        protected override void OnMouseEnter(EventArgs e) { _hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { _hover = false; _down = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnMouseDown(MouseEventArgs e) { if (e.Button == MouseButtons.Left) { _down = true; Invalidate(); } base.OnMouseDown(e); }
        protected override void OnMouseUp(MouseEventArgs e) { _down = false; Invalidate(); base.OnMouseUp(e); }
        protected override void OnEnabledChanged(EventArgs e) { Cursor = Enabled ? Cursors.Hand : Cursors.Default; Invalidate(); base.OnEnabledChanged(e); }
        protected override void OnTextChanged(EventArgs e) { Invalidate(); base.OnTextChanged(e); }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            if (Enabled && (e.KeyCode == Keys.Enter || e.KeyCode == Keys.Space))
                OnClick(EventArgs.Empty);
            base.OnKeyDown(e);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            if (Palette == null) return;
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            Color bg;
            Color fg;
            Color bd;

            if (Kind == ModernBtnKind.Primary)
            {
                bg = _down ? Palette.AccentPressed : (_hover ? Palette.AccentHover : Palette.Accent);
                fg = Palette.AccentText;
                bd = Color.Transparent;
            }
            else if (Kind == ModernBtnKind.Ghost)
            {
                bg = Color.Transparent;
                fg = _hover ? Palette.Text : Palette.TextMuted;
                bd = Color.Transparent;
            }
            else
            {
                bg = _down ? Palette.Border : (_hover ? Palette.CardAlt : Palette.Card);
                fg = Palette.Text;
                bd = Palette.BorderStrong;
            }

            if (!Enabled)
            {
                bg = Palette.CardAlt;
                fg = Palette.TextMuted;
                bd = Palette.Border;
            }

            var rect = new RectangleF(0.5f, 0.5f, Width - 2f, Height - 2f);
            using (var path = GfxUtil.RoundRect(rect, RadiusPx))
            {
                if (bg.A > 0)
                {
                    using (var br = new SolidBrush(bg))
                        e.Graphics.FillPath(br, path);
                }
                if (bd.A > 0)
                {
                    using (var pen = new Pen(bd, 1f))
                        e.Graphics.DrawPath(pen, path);
                }
            }
            TextRenderer.DrawText(e.Graphics, Text, Font, ClientRectangle, fg, AlignFlags);
        }
    }

    internal sealed class ModernInputBox : Panel
    {
        internal readonly TextBox Inner;
        internal ThemePalette Palette;
        internal float RadiusPx = 5f;
        internal float PadXPx = 9f;
        private bool _focused;

        internal ModernInputBox(Font font, ThemePalette palette)
        {
            Palette = palette;
            DoubleBuffered = true;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            Inner = new TextBox
            {
                BorderStyle = BorderStyle.None,
                Font = font,
                BackColor = palette.InputBg,
                ForeColor = palette.Text
            };
            Inner.GotFocus += (s, e) => { _focused = true; Invalidate(); };
            Inner.LostFocus += (s, e) => { _focused = false; Invalidate(); };
            Controls.Add(Inner);
        }

        internal string ValueText
        {
            get { return Inner.Text; }
            set { Inner.Text = value ?? ""; }
        }

        protected override void OnLayout(LayoutEventArgs levent)
        {
            base.OnLayout(levent);
            int padX = (int)Math.Round(PadXPx);
            int innerH = Inner.PreferredHeight;
            int y = Math.Max(2, (Height - innerH) / 2);
            Inner.SetBounds(padX, y, Math.Max(20, Width - padX * 2), innerH);
        }

        protected override void OnClick(EventArgs e)
        {
            Inner.Focus();
            base.OnClick(e);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            if (Palette == null) return;
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            var rect = new RectangleF(0.5f, 0.5f, Width - 2f, Height - 2f);
            Color bd = _focused ? Palette.Accent : Palette.BorderStrong;
            using (var path = GfxUtil.RoundRect(rect, RadiusPx))
            {
                using (var br = new SolidBrush(Palette.InputBg))
                    e.Graphics.FillPath(br, path);
                using (var pen = new Pen(bd, _focused ? 1.3f : 1f))
                    e.Graphics.DrawPath(pen, path);
            }
        }
    }

    internal sealed class ModernCheckBox : Control
    {
        internal bool Checked;
        internal ThemePalette Palette;
        internal float BoxPx = 15f;
        internal float GapPx = 8f;
        private bool _hover;

        internal ModernCheckBox()
        {
            DoubleBuffered = true;
            Cursor = Cursors.Hand;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
        }

        protected override void OnMouseEnter(EventArgs e) { _hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { _hover = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnClick(EventArgs e)
        {
            Checked = !Checked;
            Invalidate();
            base.OnClick(e);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            if (Palette == null) return;
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            float y = (Height - BoxPx) * 0.5f;
            var box = new RectangleF(1f, y, BoxPx, BoxPx);
            using (var path = GfxUtil.RoundRect(box, BoxPx * 0.24f))
            {
                if (Checked)
                {
                    using (var br = new SolidBrush(_hover ? Palette.AccentHover : Palette.Accent))
                        e.Graphics.FillPath(br, path);
                    using (var pen = new Pen(Palette.AccentText, Math.Max(1.6f, BoxPx * 0.14f)))
                    {
                        pen.StartCap = System.Drawing.Drawing2D.LineCap.Round;
                        pen.EndCap = System.Drawing.Drawing2D.LineCap.Round;
                        pen.LineJoin = System.Drawing.Drawing2D.LineJoin.Round;
                        e.Graphics.DrawLines(pen, new[]
                        {
                            new PointF(box.X + BoxPx * 0.22f, box.Y + BoxPx * 0.52f),
                            new PointF(box.X + BoxPx * 0.43f, box.Y + BoxPx * 0.72f),
                            new PointF(box.X + BoxPx * 0.78f, box.Y + BoxPx * 0.29f)
                        });
                    }
                }
                else
                {
                    using (var br = new SolidBrush(Palette.InputBg))
                        e.Graphics.FillPath(br, path);
                    using (var pen = new Pen(_hover ? Palette.TextSecondary : Palette.BorderStrong, 1.1f))
                        e.Graphics.DrawPath(pen, path);
                }
            }
            int tx = (int)Math.Ceiling(box.Right + GapPx);
            TextRenderer.DrawText(
                e.Graphics,
                Text,
                Font,
                new Rectangle(tx, 0, Math.Max(10, Width - tx), Height),
                Palette.Text,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
        }
    }

    internal sealed class ModernRadioRow : Control
    {
        internal bool Selected;
        internal ThemePalette Palette;
        internal float CirclePx = 15f;
        internal float GapPx = 10f;
        private bool _hover;

        internal ModernRadioRow()
        {
            DoubleBuffered = true;
            Cursor = Cursors.Hand;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
        }

        protected override void OnMouseEnter(EventArgs e) { _hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { _hover = false; Invalidate(); base.OnMouseLeave(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            if (Palette == null) return;
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            float y = (Height - CirclePx) * 0.5f;
            var circle = new RectangleF(1f, y, CirclePx, CirclePx);
            using (var pen = new Pen(Selected ? Palette.Accent : (_hover ? Palette.TextSecondary : Palette.BorderStrong), Selected ? 1.8f : 1.1f))
                e.Graphics.DrawEllipse(pen, circle);
            if (Selected)
            {
                float dot = CirclePx * 0.48f;
                using (var br = new SolidBrush(Palette.Accent))
                    e.Graphics.FillEllipse(br, circle.X + (CirclePx - dot) * 0.5f, circle.Y + (CirclePx - dot) * 0.5f, dot, dot);
            }
            int tx = (int)Math.Ceiling(circle.Right + GapPx);
            TextRenderer.DrawText(
                e.Graphics,
                Text,
                Font,
                new Rectangle(tx, 0, Math.Max(10, Width - tx), Height),
                Palette.Text,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
        }
    }

    internal sealed class ThinProgressBar : Control
    {
        internal int Percent;
        internal bool ErrorState;
        internal ThemePalette Palette;

        internal ThinProgressBar()
        {
            DoubleBuffered = true;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            if (Palette == null) return;
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            var track = new RectangleF(0f, 0f, Width - 1f, Height - 1f);
            float rad = track.Height * 0.5f;
            using (var path = GfxUtil.RoundRect(track, rad))
            using (var br = new SolidBrush(Palette.CardAlt))
                e.Graphics.FillPath(br, path);

            int pct = Math.Max(0, Math.Min(100, Percent));
            if (pct > 0)
            {
                float fw = Math.Max(track.Height, track.Width * (pct / 100f));
                var fillRect = new RectangleF(0f, 0f, Math.Min(track.Width, fw), track.Height);
                using (var fpath = GfxUtil.RoundRect(fillRect, rad))
                using (var br = new SolidBrush(ErrorState ? Palette.Danger : Palette.Accent))
                    e.Graphics.FillPath(br, fpath);
            }
        }
    }

    internal sealed class EllipsisLabel : Control
    {
        internal TextFormatFlags AlignFlags = TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix;

        internal EllipsisLabel()
        {
            DoubleBuffered = true;
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
        }

        protected override void OnTextChanged(EventArgs e) { Invalidate(); base.OnTextChanged(e); }
        protected override void OnForeColorChanged(EventArgs e) { Invalidate(); base.OnForeColorChanged(e); }

        protected override void OnPaint(PaintEventArgs e)
        {
            TextRenderer.DrawText(e.Graphics, Text, Font, ClientRectangle, ForeColor, AlignFlags);
        }
    }

    internal sealed class InstallForm : Form
    {
        private readonly bool _uninstallMode;
        private readonly bool _dark;
        private readonly ThemePalette _p;
        private readonly float _dpiScale;
        private readonly string _version;
        private readonly bool _isStandalone;
        private readonly string _uninstallTargetDir;

        private bool _customExpanded;
        private bool _logExpanded;
        private bool _installFailed;
        private bool _working; // files are being changed on a background thread, which ends with the window
        private bool _uninstallPurge;
        private bool _didLaunchNow;
        private bool _wantLaunchAfterInstall = true;
        private string _activeInstallDir = "";
        private int _step; // 0 = main, 1 = progress, 2 = done

        private readonly List<string> _logLines = new List<string>();
        private Panel _pageMain;
        private Panel _pageProgress;
        private Panel _pageDone;

        // Main install
        private BrandMark _logo;
        private EllipsisLabel _title;
        private EllipsisLabel _verText;
        private ModernButton _btnInstall;
        private ModernButton _btnCustomToggle;
        private Panel _customDivider;
        private EllipsisLabel _lblPath;
        private ModernInputBox _txtInstallDir;
        private ModernButton _btnBrowseInstall;
        private EllipsisLabel _lblSpaceHint;
        private ModernCheckBox _chkDesktop;
        private ModernCheckBox _chkStartMenu;
        private ModernCheckBox _chkAutostart;
        private ModernCheckBox _chkLaunch;
        private EllipsisLabel _lblMig;
        private ModernInputBox _txtMigrateDir;
        private string _autoMigrateDir = "";
        private ModernButton _btnBrowseMigrate;

        // Main uninstall
        private EllipsisLabel _lblUninstPath;
        private ModernRadioRow _radioKeep;
        private ModernRadioRow _radioPurge;
        private EllipsisLabel _lblBackup;
        private ModernInputBox _txtBackupDir;
        private ModernButton _btnBrowseBackup;
        private ModernButton _btnUninstCancel;
        private ModernButton _btnUninstOk;

        // Progress
        private BrandMark _progLogo;
        private EllipsisLabel _progTitle;
        private EllipsisLabel _progPct;
        private ThinProgressBar _progBar;
        private EllipsisLabel _progStatus;
        private ModernButton _btnLogToggle;
        private RoundedPanel _logCard;
        private TextBox _txtLog;
        private ModernButton _btnProgBack;
        private ModernButton _btnProgCopy;
        private ModernButton _btnProgRetry;

        // Done
        private BrandMark _doneLogo;
        private EllipsisLabel _doneTitle;
        private EllipsisLabel _doneSub;
        private EllipsisLabel _doneHint;
        private ModernButton _btnDoneSecondary;
        private ModernButton _btnDonePrimary;

        internal InstallForm(bool uninstallMode, float? forceDpiScale = null, bool? forceDark = null)
        {
            _uninstallMode = uninstallMode;
            _dark = forceDark.HasValue ? forceDark.Value : DwmTheme.IsSystemDark();
            _p = ThemePalette.Create(_dark);

            float detectedDpi = 96f;
            try
            {
                using (var g = Graphics.FromHwnd(IntPtr.Zero))
                    detectedDpi = g.DpiX;
            }
            catch { }
            _dpiScale = forceDpiScale.HasValue ? forceDpiScale.Value : Math.Max(1f, detectedDpi / 96f);

            var manifest = SetupCore.LoadEmbeddedManifest();
            _version = (manifest != null && !string.IsNullOrEmpty(manifest.Version)) ? manifest.Version : SetupCore.UnknownVersion;
            _isStandalone = manifest != null && manifest.Files != null &&
                manifest.Files.Any(f => string.Equals((f.Path ?? "").Replace('\\', '/'), "runtime/pythonw.exe", StringComparison.OrdinalIgnoreCase));
            _uninstallTargetDir = SetupCore.GetUninstallTarget();

            AutoScaleMode = AutoScaleMode.None;
            DoubleBuffered = true;
            Text = uninstallMode ? "卸载 WordTeX" : "WordTeX 安装";
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = _p.Bg;
            ForeColor = _p.Text;
            Font = GfxUtil.PxFont(S(13), FontStyle.Regular);

            try { Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location); } catch { }
            HandleCreated += (s, e) => DwmTheme.ApplyWindowFrame(this, _dark);

            BuildMainPage();
            BuildProgressPage();
            BuildDonePage();

            ShowStep(0);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (_working)
            {
                e.Cancel = true;
                if (e.CloseReason == CloseReason.UserClosing)
                    MessageBox.Show(this, (_uninstallMode ? "正在卸载" : "正在安装") + "，请等待完成后再关闭窗口。", Text,
                        MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            base.OnFormClosing(e);
        }

        private int S(float dp)
        {
            return (int)Math.Round(dp * _dpiScale);
        }

        private void BuildMainPage()
        {
            _pageMain = new Panel { BackColor = _p.Bg };
            Controls.Add(_pageMain);

            _logo = new BrandMark { Dark = _dark, ScaleFactor = _dpiScale };
            _pageMain.Controls.Add(_logo);

            _title = new EllipsisLabel
            {
                Text = _uninstallMode ? "卸载 WordTeX" : "WordTeX",
                Font = GfxUtil.PxFont(S(24), FontStyle.Bold),
                ForeColor = _p.Text
            };
            _pageMain.Controls.Add(_title);

            _verText = new EllipsisLabel
            {
                Text = "v" + _version,
                Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular),
                ForeColor = _p.TextMuted,
                Visible = !_uninstallMode
            };
            _pageMain.Controls.Add(_verText);

            if (!_uninstallMode)
            {
                string defaultDir = SetupCore.GetDefaultInstallDir();

                _btnInstall = new ModernButton
                {
                    Text = "立即安装",
                    Kind = ModernBtnKind.Primary,
                    Palette = _p,
                    RadiusPx = S(7),
                    Font = GfxUtil.PxFont(S(14), FontStyle.Bold)
                };
                _btnInstall.Click += (s, e) => BeginInstall();
                _pageMain.Controls.Add(_btnInstall);

                _btnCustomToggle = new ModernButton
                {
                    Text = "自定义选项 \u25BE",
                    Kind = ModernBtnKind.Ghost,
                    Palette = _p,
                    RadiusPx = S(5),
                    Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular)
                };
                _btnCustomToggle.Click += (s, e) =>
                {
                    _customExpanded = !_customExpanded;
                    _btnCustomToggle.Text = _customExpanded ? "收起选项 \u25B4" : "自定义选项 \u25BE";
                    ApplyLayout();
                };
                _pageMain.Controls.Add(_btnCustomToggle);

                _customDivider = new Panel { BackColor = _p.Border };
                _pageMain.Controls.Add(_customDivider);

                _lblPath = new EllipsisLabel
                {
                    Text = "安装路径",
                    Font = GfxUtil.PxFont(S(12), FontStyle.Regular),
                    ForeColor = _p.TextSecondary
                };
                _pageMain.Controls.Add(_lblPath);

                _txtInstallDir = new ModernInputBox(GfxUtil.PxFont(S(12.5f), FontStyle.Regular), _p)
                {
                    BackColor = _p.Bg,
                    RadiusPx = S(5),
                    PadXPx = S(9),
                    ValueText = defaultDir
                };
                _txtInstallDir.Inner.TextChanged += (s, e) => UpdateSpaceHint();
                _txtInstallDir.Inner.Leave += (s, e) => RefreshMigrationSource(_txtInstallDir.ValueText);
                _pageMain.Controls.Add(_txtInstallDir);

                _btnBrowseInstall = new ModernButton
                {
                    Text = "更改\u2026",
                    Kind = ModernBtnKind.Secondary,
                    Palette = _p,
                    RadiusPx = S(5),
                    Font = GfxUtil.PxFont(S(12), FontStyle.Regular)
                };
                _btnBrowseInstall.Click += (s, e) =>
                {
                    using (var dlg = new FolderBrowserDialog { Description = "选择 WordTeX 安装目录", SelectedPath = _txtInstallDir.ValueText })
                    {
                        if (dlg.ShowDialog(this) == DialogResult.OK)
                        {
                            string chosen = dlg.SelectedPath;
                            bool isExisting = false;
                            try { isExisting = InstallFiles.ClassifyTarget(chosen) == InstallTargetKind.ExistingWordTeX; }
                            catch { }
                            if (!isExisting && !chosen.TrimEnd('\\').EndsWith("WordTeX", StringComparison.OrdinalIgnoreCase))
                                chosen = Path.Combine(chosen, "WordTeX");
                            _txtInstallDir.ValueText = chosen;
                            RefreshMigrationSource(chosen);
                        }
                    }
                };
                _pageMain.Controls.Add(_btnBrowseInstall);

                _lblSpaceHint = new EllipsisLabel
                {
                    Font = GfxUtil.PxFont(S(11), FontStyle.Regular),
                    ForeColor = _p.TextMuted
                };
                _pageMain.Controls.Add(_lblSpaceHint);

                _chkDesktop = new ModernCheckBox { Text = "创建桌面快捷方式", Checked = true, Palette = _p, BoxPx = S(15), GapPx = S(8), Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular) };
                _chkStartMenu = new ModernCheckBox { Text = "创建开始菜单快捷方式", Checked = true, Palette = _p, BoxPx = S(15), GapPx = S(8), Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular) };
                _chkAutostart = new ModernCheckBox { Text = "开机自动启动", Checked = SetupCore.DefaultAutostart(), Palette = _p, BoxPx = S(15), GapPx = S(8), Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular) };
                _chkLaunch = new ModernCheckBox { Text = "安装完成后启动", Checked = true, Palette = _p, BoxPx = S(15), GapPx = S(8), Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular) };
                _pageMain.Controls.AddRange(new Control[] { _chkDesktop, _chkStartMenu, _chkAutostart, _chkLaunch });

                string legacyCfg = SetupCore.DetectLegacyConfigSource(defaultDir);
                _autoMigrateDir = legacyCfg;
                _lblMig = new EllipsisLabel
                {
                    Text = string.IsNullOrEmpty(legacyCfg) ? "迁移旧配置（可选）" : "迁移旧配置（已检测到）",
                    Font = GfxUtil.PxFont(S(12), FontStyle.Regular),
                    ForeColor = _p.TextSecondary
                };
                _pageMain.Controls.Add(_lblMig);

                _txtMigrateDir = new ModernInputBox(GfxUtil.PxFont(S(12), FontStyle.Regular), _p)
                {
                    BackColor = _p.Bg,
                    RadiusPx = S(5),
                    PadXPx = S(9),
                    ValueText = legacyCfg
                };
                _pageMain.Controls.Add(_txtMigrateDir);

                _btnBrowseMigrate = new ModernButton
                {
                    Text = "选择\u2026",
                    Kind = ModernBtnKind.Secondary,
                    Palette = _p,
                    RadiusPx = S(5),
                    Font = GfxUtil.PxFont(S(12), FontStyle.Regular)
                };
                _btnBrowseMigrate.Click += (s, e) =>
                {
                    using (var dlg = new FolderBrowserDialog { Description = "选择包含 config.json 的旧配置目录" })
                    {
                        if (dlg.ShowDialog(this) == DialogResult.OK)
                            _txtMigrateDir.ValueText = dlg.SelectedPath;
                    }
                };
                _pageMain.Controls.Add(_btnBrowseMigrate);

                UpdateSpaceHint();
            }
            else
            {
                _lblUninstPath = new EllipsisLabel
                {
                    Text = _uninstallTargetDir,
                    Font = GfxUtil.PxFont(S(12), FontStyle.Regular),
                    ForeColor = _p.TextMuted,
                    AlignFlags = TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.PathEllipsis | TextFormatFlags.NoPrefix
                };
                _pageMain.Controls.Add(_lblUninstPath);

                _radioKeep = new ModernRadioRow
                {
                    Selected = true,
                    Text = "保留配置文件与自定义宏（推荐）",
                    Palette = _p,
                    CirclePx = S(15),
                    GapPx = S(10),
                    Font = GfxUtil.PxFont(S(13), FontStyle.Regular)
                };
                _radioPurge = new ModernRadioRow
                {
                    Selected = false,
                    Text = "同时删除配置文件与自定义宏",
                    Palette = _p,
                    CirclePx = S(15),
                    GapPx = S(10),
                    Font = GfxUtil.PxFont(S(13), FontStyle.Regular)
                };
                _radioKeep.Click += (s, e) => { _uninstallPurge = false; _radioKeep.Selected = true; _radioPurge.Selected = false; _radioKeep.Invalidate(); _radioPurge.Invalidate(); };
                _radioPurge.Click += (s, e) => { _uninstallPurge = true; _radioKeep.Selected = false; _radioPurge.Selected = true; _radioKeep.Invalidate(); _radioPurge.Invalidate(); };
                _pageMain.Controls.Add(_radioKeep);
                _pageMain.Controls.Add(_radioPurge);

                _lblBackup = new EllipsisLabel
                {
                    Text = "备份配置至（可选）",
                    Font = GfxUtil.PxFont(S(12), FontStyle.Regular),
                    ForeColor = _p.TextSecondary
                };
                _pageMain.Controls.Add(_lblBackup);

                _txtBackupDir = new ModernInputBox(GfxUtil.PxFont(S(12), FontStyle.Regular), _p)
                {
                    BackColor = _p.Bg,
                    RadiusPx = S(5),
                    PadXPx = S(9)
                };
                _pageMain.Controls.Add(_txtBackupDir);

                _btnBrowseBackup = new ModernButton
                {
                    Text = "选择\u2026",
                    Kind = ModernBtnKind.Secondary,
                    Palette = _p,
                    RadiusPx = S(5),
                    Font = GfxUtil.PxFont(S(12), FontStyle.Regular)
                };
                _btnBrowseBackup.Click += (s, e) =>
                {
                    using (var dlg = new FolderBrowserDialog { Description = "选择配置备份目录" })
                    {
                        if (dlg.ShowDialog(this) == DialogResult.OK)
                            _txtBackupDir.ValueText = dlg.SelectedPath;
                    }
                };
                _pageMain.Controls.Add(_btnBrowseBackup);

                _btnUninstCancel = new ModernButton
                {
                    Text = "取消",
                    Kind = ModernBtnKind.Secondary,
                    Palette = _p,
                    RadiusPx = S(6),
                    Font = GfxUtil.PxFont(S(13), FontStyle.Regular)
                };
                _btnUninstCancel.Click += (s, e) => Close();
                _pageMain.Controls.Add(_btnUninstCancel);

                _btnUninstOk = new ModernButton
                {
                    Text = "卸载",
                    Kind = ModernBtnKind.Primary,
                    Palette = _p,
                    RadiusPx = S(6),
                    Font = GfxUtil.PxFont(S(13), FontStyle.Bold)
                };
                _btnUninstOk.Click += (s, e) => BeginUninstall();
                _pageMain.Controls.Add(_btnUninstOk);
            }
        }

        private void BuildProgressPage()
        {
            _pageProgress = new Panel { BackColor = _p.Bg, Visible = false };
            Controls.Add(_pageProgress);

            _progLogo = new BrandMark { Dark = _dark, ScaleFactor = _dpiScale };
            _pageProgress.Controls.Add(_progLogo);

            _progTitle = new EllipsisLabel
            {
                Text = _uninstallMode ? "正在卸载" : "正在安装",
                Font = GfxUtil.PxFont(S(19), FontStyle.Bold),
                ForeColor = _p.Text
            };
            _pageProgress.Controls.Add(_progTitle);

            _progPct = new EllipsisLabel
            {
                Text = "0%",
                Font = GfxUtil.PxFont(S(15), FontStyle.Regular),
                ForeColor = _p.TextSecondary,
                AlignFlags = TextFormatFlags.Right | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine
            };
            _pageProgress.Controls.Add(_progPct);

            _progBar = new ThinProgressBar { Percent = 0, Palette = _p };
            _pageProgress.Controls.Add(_progBar);

            _progStatus = new EllipsisLabel
            {
                Text = "正在准备…",
                Font = GfxUtil.PxFont(S(12), FontStyle.Regular),
                ForeColor = _p.TextMuted
            };
            _pageProgress.Controls.Add(_progStatus);

            _btnLogToggle = new ModernButton
            {
                Text = "详细信息 \u25B8",
                Kind = ModernBtnKind.Ghost,
                Palette = _p,
                RadiusPx = S(4),
                AlignFlags = TextFormatFlags.Right | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix,
                Font = GfxUtil.PxFont(S(11.5f), FontStyle.Regular)
            };
            _btnLogToggle.Click += (s, e) =>
            {
                _logExpanded = !_logExpanded;
                _btnLogToggle.Text = _logExpanded ? "详细信息 \u25BE" : "详细信息 \u25B8";
                ApplyLayout();
            };
            _pageProgress.Controls.Add(_btnLogToggle);

            _logCard = new RoundedPanel
            {
                BackColor = _p.Bg,
                FillColor = _p.InputBg,
                BorderColor = _p.Border,
                RadiusPx = S(6),
                Visible = false
            };
            _txtLog = new TextBox
            {
                Multiline = true,
                ReadOnly = true,
                BorderStyle = BorderStyle.None,
                ScrollBars = ScrollBars.Vertical,
                BackColor = _p.InputBg,
                ForeColor = _p.TextSecondary,
                Font = GfxUtil.MonoPxFont(S(11))
            };
            _txtLog.HandleCreated += (s, e) =>
            {
                if (_dark)
                {
                    try { GfxUtil.SetWindowTheme(_txtLog.Handle, "DarkMode_Explorer", null); } catch { }
                }
            };
            _logCard.Controls.Add(_txtLog);
            _pageProgress.Controls.Add(_logCard);

            _btnProgBack = new ModernButton
            {
                Text = "返回",
                Kind = ModernBtnKind.Secondary,
                Palette = _p,
                RadiusPx = S(6),
                Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular),
                Visible = false
            };
            _btnProgBack.Click += (s, e) => ShowStep(0);
            _pageProgress.Controls.Add(_btnProgBack);

            _btnProgCopy = new ModernButton
            {
                Text = "复制日志",
                Kind = ModernBtnKind.Secondary,
                Palette = _p,
                RadiusPx = S(6),
                Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular),
                Visible = false
            };
            _btnProgCopy.Click += (s, e) =>
            {
                try { Clipboard.SetText(string.Join(Environment.NewLine, _logLines)); } catch { }
                _btnProgCopy.Text = "已复制";
            };
            _pageProgress.Controls.Add(_btnProgCopy);

            _btnProgRetry = new ModernButton
            {
                Text = "重试",
                Kind = ModernBtnKind.Primary,
                Palette = _p,
                RadiusPx = S(6),
                Font = GfxUtil.PxFont(S(12.5f), FontStyle.Bold),
                Visible = false
            };
            _btnProgRetry.Click += (s, e) =>
            {
                if (_uninstallMode) BeginUninstall();
                else BeginInstall();
            };
            _pageProgress.Controls.Add(_btnProgRetry);
        }

        private void BuildDonePage()
        {
            _pageDone = new Panel { BackColor = _p.Bg, Visible = false };
            Controls.Add(_pageDone);

            _doneLogo = new BrandMark { Dark = _dark, ScaleFactor = _dpiScale };
            _pageDone.Controls.Add(_doneLogo);

            _doneTitle = new EllipsisLabel
            {
                Text = _uninstallMode ? "卸载完成" : "安装完成",
                Font = GfxUtil.PxFont(S(21), FontStyle.Bold),
                ForeColor = _p.Text
            };
            _pageDone.Controls.Add(_doneTitle);

            _doneSub = new EllipsisLabel
            {
                Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular),
                ForeColor = _p.TextSecondary,
                AlignFlags = TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.PathEllipsis | TextFormatFlags.NoPrefix
            };
            _pageDone.Controls.Add(_doneSub);

            _doneHint = new EllipsisLabel
            {
                Text = _uninstallMode ? "" : "在 Word 或 WPS 正文中按 \\ 即可唤出公式框",
                Font = GfxUtil.PxFont(S(12), FontStyle.Regular),
                ForeColor = _p.TextMuted,
                Visible = !_uninstallMode
            };
            _pageDone.Controls.Add(_doneHint);

            if (!_uninstallMode)
            {
                _btnDoneSecondary = new ModernButton
                {
                    Text = "完成",
                    Kind = ModernBtnKind.Secondary,
                    Palette = _p,
                    RadiusPx = S(6),
                    Font = GfxUtil.PxFont(S(13), FontStyle.Regular)
                };
                _btnDoneSecondary.Click += (s, e) => Close();
                _pageDone.Controls.Add(_btnDoneSecondary);

                _btnDonePrimary = new ModernButton
                {
                    Text = "立即启动",
                    Kind = ModernBtnKind.Primary,
                    Palette = _p,
                    RadiusPx = S(6),
                    Font = GfxUtil.PxFont(S(13), FontStyle.Bold)
                };
                _btnDonePrimary.Click += (s, e) =>
                {
                    if (_wantLaunchAfterInstall) LaunchInstalledWordTeX();
                    Close();
                };
                _pageDone.Controls.Add(_btnDonePrimary);
            }
            else
            {
                _btnDonePrimary = new ModernButton
                {
                    Text = "关闭",
                    Kind = ModernBtnKind.Primary,
                    Palette = _p,
                    RadiusPx = S(6),
                    Font = GfxUtil.PxFont(S(13), FontStyle.Bold)
                };
                _btnDonePrimary.Click += (s, e) => Close();
                _pageDone.Controls.Add(_btnDonePrimary);
            }
        }

        private void UpdateSpaceHint()
        {
            if (_txtInstallDir == null || _lblSpaceHint == null) return;
            string raw = (_txtInstallDir.ValueText ?? "").Trim();
            if (string.IsNullOrEmpty(raw))
            {
                _lblSpaceHint.Text = "请选择安装路径";
                _lblSpaceHint.ForeColor = _p.Warning;
                return;
            }
            string req = _isStandalone ? "约需 180 MB" : "约需 30 MB";
            string avail = "";
            bool low = false;
            bool shared = false;
            try
            {
                string root = Path.GetPathRoot(Path.GetFullPath(raw));
                if (!string.IsNullOrEmpty(root))
                {
                    var di = new DriveInfo(root);
                    if (di.IsReady)
                    {
                        double freeGb = di.AvailableFreeSpace / (1024.0 * 1024.0 * 1024.0);
                        low = di.AvailableFreeSpace < 300L * 1024L * 1024L;
                        avail = " · 可用 " + freeGb.ToString("0.0") + " GB";
                        shared = InstallFiles.IsWritableByOthers(raw);
                    }
                }
            }
            catch { }
            _lblSpaceHint.Text = req + avail + (shared ? " · 注意：本机其他用户也能修改此目录" : " · 配置存放在安装目录 config 中");
            _lblSpaceHint.ForeColor = low || shared ? _p.Warning : _p.TextMuted;
        }

        internal void SetDemoState(int step, bool customExpanded, bool logExpanded, int pct, string status)
        {
            _customExpanded = customExpanded;
            if (_btnCustomToggle != null)
                _btnCustomToggle.Text = _customExpanded ? "收起选项 \u25B4" : "自定义选项 \u25BE";
            _logExpanded = logExpanded;
            ShowStep(step);
            if (step == 1) UpdateProgress(pct, status);
        }

        private void ShowStep(int step)
        {
            _step = step;
            _pageMain.Visible = (step == 0);
            _pageProgress.Visible = (step == 1);
            _pageDone.Visible = (step == 2);
            ApplyLayout();
        }

        private void ApplyLayout()
        {
            int wDp = 520;
            int hDp;
            if (_step == 0)
            {
                if (_uninstallMode) hDp = 316;
                else hDp = _customExpanded ? 500 : 276;
            }
            else if (_step == 1)
            {
                hDp = _logExpanded ? 344 : 186;
                if (_installFailed && !_logExpanded) hDp = 240;
            }
            else
            {
                hDp = _uninstallMode ? 196 : 224;
            }

            int totalW = S(wDp);
            int totalH = S(hDp);
            ClientSize = new Size(totalW, totalH);

            int pad = S(30);
            int cw = totalW - pad * 2;

            _pageMain.SetBounds(0, 0, totalW, totalH);
            _pageProgress.SetBounds(0, 0, totalW, totalH);
            _pageDone.SetBounds(0, 0, totalW, totalH);

            if (!_uninstallMode)
            {
                // Clean centered minimal installer hero (WeChat / Notion / VS Code style)
                int logoSz = S(54);
                int titleW = TextRenderer.MeasureText(_title.Text, _title.Font, Size.Empty, TextFormatFlags.NoPadding).Width;
                int verW = TextRenderer.MeasureText(_verText.Text, _verText.Font, Size.Empty, TextFormatFlags.NoPadding).Width;
                int pairW = logoSz + S(16) + titleW + S(8) + verW;
                int startX = (totalW - pairW) / 2;
                int topY = S(46);

                _logo.SetBounds(startX, topY, logoSz, logoSz);
                _title.SetBounds(startX + logoSz + S(16), topY + S(10), titleW + S(6), S(34));
                _verText.SetBounds(startX + logoSz + S(16) + titleW + S(8), topY + S(20), verW + S(6), S(20));

                int btnW = S(210);
                int btnH = S(42);
                _btnInstall.SetBounds((totalW - btnW) / 2, S(138), btnW, btnH);

                int togW = S(120);
                _btnCustomToggle.SetBounds((totalW - togW) / 2, S(196), togW, S(28));

                _customDivider.Visible = _customExpanded;
                _lblPath.Visible = _customExpanded;
                _txtInstallDir.Visible = _customExpanded;
                _btnBrowseInstall.Visible = _customExpanded;
                _lblSpaceHint.Visible = _customExpanded;
                _chkDesktop.Visible = _customExpanded;
                _chkStartMenu.Visible = _customExpanded;
                _chkAutostart.Visible = _customExpanded;
                _chkLaunch.Visible = _customExpanded;
                _lblMig.Visible = _customExpanded;
                _txtMigrateDir.Visible = _customExpanded;
                _btnBrowseMigrate.Visible = _customExpanded;

                if (_customExpanded)
                {
                    int y = S(242);
                    _customDivider.SetBounds(pad, y, cw, 1);
                    y += S(16);

                    int browseW = S(72);
                    int inpW = cw - browseW - S(8);

                    _lblPath.SetBounds(pad, y, cw, S(20));
                    y += S(24);
                    _txtInstallDir.SetBounds(pad, y, inpW, S(32));
                    _btnBrowseInstall.SetBounds(pad + inpW + S(8), y, browseW, S(32));
                    y += S(36);
                    _lblSpaceHint.SetBounds(pad, y, cw, S(18));
                    y += S(28);

                    int half = cw / 2;
                    _chkDesktop.SetBounds(pad, y, half - S(6), S(24));
                    _chkStartMenu.SetBounds(pad + half + S(6), y, half - S(6), S(24));
                    y += S(28);
                    _chkAutostart.SetBounds(pad, y, half - S(6), S(24));
                    _chkLaunch.SetBounds(pad + half + S(6), y, half - S(6), S(24));
                    y += S(34);

                    _lblMig.SetBounds(pad, y, cw, S(20));
                    y += S(24);
                    _txtMigrateDir.SetBounds(pad, y, inpW, S(32));
                    _btnBrowseMigrate.SetBounds(pad + inpW + S(8), y, browseW, S(32));
                }
            }
            else
            {
                _logo.SetBounds(pad, S(28), S(42), S(42));
                _title.SetBounds(pad + S(54), S(25), cw - S(54), S(30));
                _lblUninstPath.SetBounds(pad + S(54), S(54), cw - S(54), S(20));

                _radioKeep.SetBounds(pad, S(96), cw, S(28));
                _radioPurge.SetBounds(pad, S(128), cw, S(28));

                _lblBackup.SetBounds(pad, S(172), cw, S(20));
                int browseW = S(72);
                int inpW = cw - browseW - S(8);
                _txtBackupDir.SetBounds(pad, S(196), inpW, S(32));
                _btnBrowseBackup.SetBounds(pad + inpW + S(8), S(196), browseW, S(32));

                _btnUninstCancel.SetBounds(totalW - pad - S(194), S(250), S(90), S(34));
                _btnUninstOk.SetBounds(totalW - pad - S(94), S(250), S(94), S(34));
            }

            // Progress page
            _progLogo.SetBounds(pad, S(32), S(40), S(40));
            _progTitle.SetBounds(pad + S(52), S(36), cw - S(130), S(30));
            _progPct.SetBounds(totalW - pad - S(72), S(40), S(72), S(24));
            _progBar.SetBounds(pad, S(96), cw, S(6));
            _progStatus.SetBounds(pad, S(116), cw - S(90), S(22));
            _btnLogToggle.SetBounds(totalW - pad - S(86), S(114), S(86), S(24));

            _logCard.Visible = _logExpanded;
            if (_logExpanded)
            {
                _logCard.SetBounds(pad, S(150), cw, S(136));
                _txtLog.SetBounds(S(10), S(8), cw - S(20), S(120));
            }

            int errY = _logExpanded ? S(298) : S(168);
            _btnProgBack.Visible = _installFailed;
            _btnProgCopy.Visible = _installFailed;
            _btnProgRetry.Visible = _installFailed;
            if (_installFailed)
            {
                _btnProgBack.SetBounds(pad, errY, S(76), S(32));
                _btnProgCopy.SetBounds(totalW - pad - S(182), errY, S(90), S(32));
                _btnProgRetry.SetBounds(totalW - pad - S(82), errY, S(82), S(32));
            }

            // Done page
            _doneLogo.SetBounds(pad, S(36), S(46), S(46));
            _doneTitle.SetBounds(pad + S(60), S(34), cw - S(60), S(30));
            _doneSub.SetBounds(pad + S(60), S(66), cw - S(60), S(20));

            if (!_uninstallMode)
            {
                _doneHint.SetBounds(pad, S(114), cw, S(22));
                _btnDoneSecondary.SetBounds(totalW - pad - S(206), S(158), S(86), S(36));
                _btnDonePrimary.SetBounds(totalW - pad - S(110), S(158), S(110), S(36));
            }
            else
            {
                _btnDonePrimary.SetBounds(totalW - pad - S(96), S(132), S(96), S(36));
            }
        }

        private void AppendLog(string line)
        {
            if (InvokeRequired)
            {
                BeginInvoke(new Action<string>(AppendLog), line);
                return;
            }
            _logLines.Add(line);
            _txtLog.AppendText((_txtLog.TextLength > 0 ? Environment.NewLine : "") + line);
        }

        private void UpdateProgress(int pct, string status)
        {
            if (InvokeRequired)
            {
                BeginInvoke(new Action<int, string>(UpdateProgress), pct, status);
                return;
            }
            _progBar.Percent = pct;
            _progBar.Invalidate();
            _progPct.Text = pct + "%";
            _progStatus.Text = status;
        }

        /// <summary>Re-detect the old configuration for the chosen path, unless the user picked one.</summary>
        private void RefreshMigrationSource(string targetDir)
        {
            if (!string.Equals(_txtMigrateDir.ValueText ?? "", _autoMigrateDir, StringComparison.Ordinal)) return;
            _autoMigrateDir = SetupCore.DetectLegacyConfigSource(targetDir);
            _txtMigrateDir.ValueText = _autoMigrateDir;
            _lblMig.Text = _autoMigrateDir.Length == 0 ? "迁移旧配置（可选）" : "迁移旧配置（已检测到）";
            _lblMig.Invalidate();
        }

        private async void BeginInstall()
        {
            string raw = (_txtInstallDir.ValueText ?? "").Trim();
            if (string.IsNullOrEmpty(raw))
            {
                _customExpanded = true;
                _btnCustomToggle.Text = "收起选项 \u25B4";
                ApplyLayout();
                _txtInstallDir.Inner.Focus();
                return;
            }

            string target;
            string previous;
            bool removePrevious = false;
            try
            {
                target = InstallFiles.ResolveInstallTarget(raw, true);
                _txtInstallDir.ValueText = target; // the wizard may have appended its own subfolder
                RefreshMigrationSource(target);
                previous = SetupCore.FindPreviousInstall(target);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, ex.Message, "无法安装到该目录", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            string mig = (_txtMigrateDir.ValueText ?? "").Trim();
            bool migOffline = mig.Length > 0 && !Directory.Exists(mig) && !File.Exists(mig);
            if (migOffline && mig != _autoMigrateDir) // the location of a detected directory is carried over
            {
                MessageBox.Show(this, "旧配置目录不存在：\n" + mig + "\n\n请重新选择，或清空该项。", "迁移旧配置", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            if (previous != null)
            {
                var answer = MessageBox.Show(this,
                    "将安装到新目录：\n" + target + "\n\n" +
                    (mig.Length > 0 ? "旧配置来源：\n" + mig : "未选择迁移旧配置。") +
                    (migOffline ? "\n（当前不可用，将保留它的位置，恢复后即可使用）" : "") + "\n\n" +
                    "原来的版本位于：\n" + previous + "\n\n" +
                    "安装成功后，是否删除旧目录中的程序文件？\n" +
                    "选“否”则原样保留；选“是”也会保留其中的配置和其他文件。",
                    "旧版本如何处理", MessageBoxButtons.YesNoCancel, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
                if (answer == DialogResult.Cancel) return;
                removePrevious = answer == DialogResult.Yes;
            }

            _installFailed = false;
            _activeInstallDir = target;
            _logLines.Clear();
            _txtLog.Clear();
            _progBar.ErrorState = false;
            _progTitle.Text = "正在安装";
            _btnProgCopy.Text = "复制日志";
            _logExpanded = false;
            _btnLogToggle.Text = "详细信息 \u25B8";

            bool desk = _chkDesktop.Checked;
            bool menu = _chkStartMenu.Checked;
            bool auto = _chkAutostart.Checked;
            _wantLaunchAfterInstall = _chkLaunch.Checked;

            ShowStep(1);
            UpdateProgress(2, "正在准备…");

            _working = true;
            try
            {
                await Task.Run(() =>
                {
                    using (InstallFiles.AcquireLock(target, 2000))
                        SetupCore.PerformInstall(target, mig, desk, menu, auto, AppendLog, false, UpdateProgress);
                    if (!removePrevious) return;
                    try
                    {
                        using (InstallFiles.AcquireLock(previous, 2000))
                        {
                            SetupCore.StopRunningWordTeX(previous, AppendLog);
                            var left = InstallFiles.RemoveProgramFiles(previous, false, null, AppendLog);
                            AppendLog(left.Count == 0
                                ? "已删除旧目录中的程序文件：" + previous
                                : "旧目录中有 " + left.Count + " 个文件被占用，未能删除：" + previous);
                        }
                    }
                    catch (Exception ex) { AppendLog("清理旧目录失败：" + ex.Message); }
                });
                _working = false;
                _doneSub.Text = target;
                _btnDonePrimary.Text = _wantLaunchAfterInstall ? "立即启动" : "完成";
                _btnDoneSecondary.Visible = _wantLaunchAfterInstall;
                ShowStep(2);
            }
            catch (Exception ex)
            {
                _working = false;
                _installFailed = true;
                _progBar.ErrorState = true;
                _progBar.Invalidate();
                _progTitle.Text = "安装失败";
                _progStatus.Text = ex.Message.Split('\n')[0];
                _logExpanded = true;
                _btnLogToggle.Text = "详细信息 \u25BE";
                AppendLog("错误：" + ex.Message);
                ApplyLayout();
            }
        }

        private async void BeginUninstall()
        {
            _installFailed = false;
            _logLines.Clear();
            _txtLog.Clear();
            _progBar.ErrorState = false;
            _progTitle.Text = "正在卸载";
            _btnProgCopy.Text = "复制日志";
            _logExpanded = false;
            _btnLogToggle.Text = "详细信息 \u25B8";

            bool purge = _uninstallPurge;
            string backup = (_txtBackupDir.ValueText ?? "").Trim();
            string target = _uninstallTargetDir;

            ShowStep(1);
            UpdateProgress(20, "正在停止进程…");

            _working = true;
            try
            {
                await Task.Run(() =>
                {
                    UpdateProgress(55, "正在移除文件…");
                    SetupCore.PerformUninstall(target, purge, backup, AppendLog, 2000);
                    UpdateProgress(100, "卸载完成");
                });
                _working = false;
                _doneSub.Text = purge ? "程序与配置文件均已清除" : "程序已移除，配置文件已保留";
                ShowStep(2);
            }
            catch (Exception ex)
            {
                _working = false;
                _installFailed = true;
                _progBar.ErrorState = true;
                _progBar.Invalidate();
                _progTitle.Text = "卸载失败";
                _progStatus.Text = ex.Message.Split('\n')[0];
                _logExpanded = true;
                _btnLogToggle.Text = "详细信息 \u25BE";
                AppendLog("错误：" + ex.Message);
                ApplyLayout();
            }
        }

        private void LaunchInstalledWordTeX()
        {
            if (_didLaunchNow || string.IsNullOrEmpty(_activeInstallDir)) return;
            try
            {
                string launcherExe = Path.Combine(_activeInstallDir, "WordTeX.exe");
                if (File.Exists(launcherExe))
                {
                    Process.Start(new ProcessStartInfo
                    {
                        FileName = launcherExe,
                        WorkingDirectory = _activeInstallDir,
                        UseShellExecute = false
                    });
                    _didLaunchNow = true;
                }
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "启动 WordTeX 失败：\n" + ex.Message, "启动提示", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }
    }

    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            SetupCore.UseSystemDllsOnly();
            string exeName = Path.GetFileNameWithoutExtension(Assembly.GetExecutingAssembly().Location) ?? "";
            bool isUninstall = exeName.IndexOf("uninstall", StringComparison.OrdinalIgnoreCase) >= 0
                || args.Any(a => string.Equals(a, "--uninstall", StringComparison.OrdinalIgnoreCase) || string.Equals(a, "/uninstall", StringComparison.OrdinalIgnoreCase));
            bool silent = args.Any(a => string.Equals(a, "--silent", StringComparison.OrdinalIgnoreCase) || string.Equals(a, "/S", StringComparison.OrdinalIgnoreCase));

            string argInstallDir = GetOption(args, "--install-dir");
            string argMigrateFrom = GetOption(args, "--migrate-from");
            string argBackupTo = GetOption(args, "--backup-config");
            bool purgeConfig = args.Any(a => string.Equals(a, "--purge-config", StringComparison.OrdinalIgnoreCase));
            bool noShortcuts = args.Any(a => string.Equals(a, "--no-shortcuts", StringComparison.OrdinalIgnoreCase));
            bool noAutostart = args.Any(a => string.Equals(a, "--no-autostart", StringComparison.OrdinalIgnoreCase));
            bool noLaunch = args.Any(a => string.Equals(a, "--no-launch", StringComparison.OrdinalIgnoreCase));
            bool keepDataLocation = args.Any(a => string.Equals(a, "--keep-data-location", StringComparison.OrdinalIgnoreCase));

            if (silent)
            {
                Action<string> silentLog = null;
                try
                {
                    if (isUninstall)
                    {
                        silentLog = SetupCore.OpenSilentLog(Path.Combine(SetupCore.StateDir(), "setup.log"), true);
                        silentLog("静默卸载 WordTeX");
                        SetupCore.PerformUninstall(argInstallDir, purgeConfig, argBackupTo, silentLog, InstallFiles.SilentLockWaitMs);
                        return 0;
                    }
                    return SetupCore.RunSilentInstall(argInstallDir, argMigrateFrom, !noShortcuts,
                        !noAutostart && SetupCore.DefaultAutostart(), !noLaunch, keepDataLocation);
                }
                catch (InstallBusyException ex)
                {
                    return SetupCore.ReportBusy(ex);
                }
                catch (Exception ex)
                {
                    if (silentLog != null) silentLog("错误：" + ex);
                    Console.Error.WriteLine(ex.Message);
                    return 1;
                }
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new InstallForm(isUninstall));
            return 0;
        }

        private static string GetOption(string[] args, string flag)
        {
            for (int i = 0; i < args.Length - 1; i++)
            {
                if (string.Equals(args[i], flag, StringComparison.OrdinalIgnoreCase))
                    return args[i + 1];
            }
            return null;
        }
    }
}
