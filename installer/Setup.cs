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

namespace WordTeXSetup
{
    internal sealed class PayloadEntry
    {
        public string Path { get; set; }
        public string Resource { get; set; }
        public string Sha256 { get; set; }
    }

    internal sealed class PayloadManifest
    {
        public string Version { get; set; }
        public List<PayloadEntry> Files { get; set; }
    }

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
        internal const string RegAppKey = @"Software\WordTeX";
        internal const string RegUninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\WordTeX";
        internal const string RegRunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        internal const string RegFontsKey = @"Software\Microsoft\Windows NT\CurrentVersion\Fonts";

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

        internal static bool HasActiveExternalDataLocation(string targetInstallDir)
        {
            if (string.IsNullOrWhiteSpace(targetInstallDir)) return false;
            try
            {
                string ptrFile = Path.Combine(targetInstallDir, "data_location.json");
                if (!File.Exists(ptrFile)) return false;
                var ser = new JavaScriptSerializer();
                var dict = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(ptrFile, Encoding.UTF8));
                if (dict == null || !dict.ContainsKey("data_dir")) return false;
                string rawTarget = Convert.ToString(dict["data_dir"]).Trim();
                if (string.IsNullOrEmpty(rawTarget)) return false;
                string resolved = Path.IsPathRooted(rawTarget)
                    ? Path.GetFullPath(rawTarget)
                    : Path.GetFullPath(Path.Combine(targetInstallDir, rawTarget));
                return Directory.Exists(resolved);
            }
            catch
            {
                return false;
            }
        }

        internal static bool HasExistingConfig(string targetInstallDir)
        {
            if (string.IsNullOrWhiteSpace(targetInstallDir)) return false;
            try
            {
                if (File.Exists(Path.Combine(targetInstallDir, "config", "config.json")))
                    return true;
                return HasActiveExternalDataLocation(targetInstallDir);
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
                    if (!string.Equals(Path.GetFullPath(prevInstall).TrimEnd('\\'), Path.GetFullPath(targetInstallDir).TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
                    {
                        string prevCfg = Path.Combine(prevInstall, "config");
                        if (File.Exists(Path.Combine(prevCfg, "config.json")))
                            return prevCfg;
                    }
                }
                catch { }
            }

            string appDataCfg = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "WordTeX");
            if (File.Exists(Path.Combine(appDataCfg, "config.json")))
                return appDataCfg;

            return "";
        }

        internal static void StopRunningWordTeX(Action<string> log)
        {
            try
            {
                int selfPid = Process.GetCurrentProcess().Id;
                foreach (var proc in Process.GetProcesses())
                {
                    try
                    {
                        if (proc.Id == selfPid) continue;
                        string pname = proc.ProcessName ?? "";
                        if (string.Equals(pname, "WordTeX", StringComparison.OrdinalIgnoreCase))
                        {
                            log("正在停止后台运行的 WordTeX.exe ...");
                            proc.Kill();
                            proc.WaitForExit(2000);
                        }
                    }
                    catch { }
                }

                // Also stop python/pythonw running WordTeX.pyw via WMIC / PowerShell CIM query
                var psi = new ProcessStartInfo
                {
                    FileName = "powershell.exe",
                    Arguments = "-NoProfile -ExecutionPolicy Bypass -Command \"Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -like '*WordTeX.pyw*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }\"",
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                using (var p = Process.Start(psi))
                {
                    if (p != null) p.WaitForExit(5000);
                }
            }
            catch { }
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

            foreach (string drive in new[] { "C:\\", "D:\\", "E:\\" })
            {
                foreach (string rel in new[] { "Anaconda3", "Miniconda3", "ProgramData\\anaconda3", "ProgramData\\miniconda3" })
                {
                    string p = Path.Combine(drive, rel, "python.exe");
                    if (File.Exists(p)) candidates.Add(p);
                }
            }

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

        internal static bool EnsurePythonDependencies(string pyExe, string installDir, Action<string> log, out string finalPyExe)
        {
            finalPyExe = pyExe;
            if (HasRequiredDeps(pyExe))
            {
                log("已确认 Python 依赖包（PyQt5、pywin32、lxml、latex2mathml）就绪。");
                return true;
            }

            string reqFile = Path.Combine(installDir, "requirements.txt");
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
                RedirectStandardError = true
            };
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

        private static string ComputeSha256Hex(string filePath)
        {
            using (var sha = SHA256.Create())
            using (var fs = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                byte[] hash = sha.ComputeHash(fs);
                var sb = new StringBuilder(hash.Length * 2);
                foreach (byte b in hash) sb.Append(b.ToString("x2"));
                return sb.ToString();
            }
        }

        private static void RemoveIfCaseMismatch(string targetPath)
        {
            try
            {
                if (!File.Exists(targetPath)) return;
                string dir = Path.GetDirectoryName(targetPath);
                string wantName = Path.GetFileName(targetPath);
                if (string.IsNullOrEmpty(dir) || string.IsNullOrEmpty(wantName)) return;
                foreach (string existing in Directory.GetFiles(dir, wantName))
                {
                    string actualName = Path.GetFileName(existing);
                    if (string.Equals(actualName, wantName, StringComparison.OrdinalIgnoreCase)
                        && !string.Equals(actualName, wantName, StringComparison.Ordinal))
                    {
                        File.Delete(existing);
                    }
                }
            }
            catch { }
        }

        private static string SafeResolveUnderRoot(string rootFull, string relPath)
        {
            string normRoot = Path.GetFullPath(rootFull).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar) + Path.DirectorySeparatorChar;
            string combined = Path.GetFullPath(Path.Combine(normRoot, relPath.Replace('/', Path.DirectorySeparatorChar)));
            if (!combined.StartsWith(normRoot, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("安装包包含越界路径：" + relPath);
            return combined;
        }

        private static void CleanupStaleFilesFromPreviousManifest(string fullInstall, PayloadManifest newManifest, Action<string> log)
        {
            string statePath = Path.Combine(fullInstall, "installed_manifest.json");
            if (!File.Exists(statePath)) return;
            try
            {
                var ser = new JavaScriptSerializer();
                var prev = ser.Deserialize<PayloadManifest>(File.ReadAllText(statePath, Encoding.UTF8));
                if (prev == null || prev.Files == null) return;
                var keepSet = new HashSet<string>(
                    newManifest.Files.Select(f => f.Path.Replace('\\', '/')),
                    StringComparer.OrdinalIgnoreCase);
                int removed = 0;
                foreach (var oldEntry in prev.Files)
                {
                    if (string.IsNullOrEmpty(oldEntry.Path)) continue;
                    string normRel = oldEntry.Path.Replace('\\', '/');
                    if (keepSet.Contains(normRel)) continue;
                    if (normRel.StartsWith("config/", StringComparison.OrdinalIgnoreCase)
                        || string.Equals(normRel, "data_location.json", StringComparison.OrdinalIgnoreCase)
                        || string.Equals(normRel, "runtime.json", StringComparison.OrdinalIgnoreCase)
                        || string.Equals(normRel, "Uninstall.exe", StringComparison.OrdinalIgnoreCase))
                        continue;
                    string oldFile = SafeResolveUnderRoot(fullInstall, normRel);
                    if (File.Exists(oldFile))
                    {
                        try { File.Delete(oldFile); removed++; } catch { }
                    }
                }
                if (removed > 0) log("已清理旧版本残留文件 " + removed + " 项。");
            }
            catch { }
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

        internal static void PerformInstall(
            string installDir,
            string migrateFromDir,
            bool desktopShortcut,
            bool startMenuShortcut,
            bool autostart,
            bool launchNow,
            Action<string> log,
            bool keepDataLocation = false,
            Action<int, string> progress = null)
        {
            Action<int, string> report = (pct, status) =>
            {
                if (progress != null)
                    progress(Math.Max(0, Math.Min(100, pct)), status);
            };
            string fullInstall = Path.GetFullPath(installDir.Trim());
            string configDir = Path.Combine(fullInstall, "config");
            report(3, "正在准备安装目录…");
            log("目标安装路径：" + fullInstall);
            log("本地配置目录：" + configDir);

            report(6, "正在检查并停止旧版后台进程…");
            StopRunningWordTeX(log);
            Directory.CreateDirectory(fullInstall);
            Directory.CreateDirectory(configDir);

            var manifest = LoadEmbeddedManifest();
            string version = (manifest != null && !string.IsNullOrEmpty(manifest.Version)) ? manifest.Version : "0.3.1";

            if (manifest != null && manifest.Files != null)
            {
                var asm = Assembly.GetExecutingAssembly();
                var expectedHashes = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var e in manifest.Files)
                {
                    if (!string.IsNullOrEmpty(e.Path) && !string.IsNullOrEmpty(e.Sha256))
                        expectedHashes[e.Path.Replace('\\', '/')] = e.Sha256.Trim().ToLowerInvariant();
                }

                int totalFiles = Math.Max(1, manifest.Files.Count);
                int doneFiles = 0;
                int lastPct = 8;

                using (var zipStream = asm.GetManifestResourceStream("WordTeX.Payload.zip"))
                {
                    if (zipStream != null)
                    {
                        using (var archive = new ZipArchive(zipStream, ZipArchiveMode.Read))
                        {
                            int archiveCount = archive.Entries.Count(x => !string.IsNullOrEmpty(x.Name));
                            if (archiveCount > 0) totalFiles = archiveCount;
                            foreach (var ze in archive.Entries)
                            {
                                if (string.IsNullOrEmpty(ze.Name)) continue; // directory entry
                                string rel = ze.FullName.Replace('\\', '/');
                                string destFile = SafeResolveUnderRoot(fullInstall, rel);
                                string destParent = Path.GetDirectoryName(destFile);
                                if (!string.IsNullOrEmpty(destParent)) Directory.CreateDirectory(destParent);
                                RemoveIfCaseMismatch(destFile);
                                ExtractToFileWithRetry(ze, destFile);
                                string expHash;
                                if (expectedHashes.TryGetValue(rel, out expHash) && !string.IsNullOrEmpty(expHash))
                                {
                                    string actualHash = ComputeSha256Hex(destFile);
                                    if (!string.Equals(actualHash, expHash, StringComparison.OrdinalIgnoreCase))
                                        throw new InvalidOperationException("程序文件完整性校验失败：" + rel);
                                }
                                doneFiles++;
                                int pct = 8 + (int)((doneFiles * 68L) / totalFiles);
                                if (pct != lastPct || doneFiles == totalFiles)
                                {
                                    lastPct = pct;
                                    report(pct, "正在解压并校验程序文件（" + doneFiles + " / " + totalFiles + "）…");
                                }
                            }
                        }
                    }
                    else
                    {
                        // Backward-compatible per-file embedded resource fallback
                        foreach (var entry in manifest.Files)
                        {
                            string rel = entry.Path.Replace('\\', '/');
                            string destFile = SafeResolveUnderRoot(fullInstall, rel);
                            string destParent = Path.GetDirectoryName(destFile);
                            if (!string.IsNullOrEmpty(destParent)) Directory.CreateDirectory(destParent);
                            RemoveIfCaseMismatch(destFile);
                            using (var rs = asm.GetManifestResourceStream(entry.Resource))
                            {
                                if (rs == null) throw new InvalidOperationException("安装包资源缺失：" + entry.Resource);
                                using (var fs = new FileStream(destFile, FileMode.Create, FileAccess.Write))
                                {
                                    rs.CopyTo(fs);
                                }
                            }
                            string expHash;
                            if (expectedHashes.TryGetValue(rel, out expHash) && !string.IsNullOrEmpty(expHash))
                            {
                                string actualHash = ComputeSha256Hex(destFile);
                                if (!string.Equals(actualHash, expHash, StringComparison.OrdinalIgnoreCase))
                                    throw new InvalidOperationException("程序文件完整性校验失败：" + rel);
                            }
                            doneFiles++;
                            int pct = 8 + (int)((doneFiles * 68L) / totalFiles);
                            if (pct != lastPct || doneFiles == totalFiles)
                            {
                                lastPct = pct;
                                report(pct, "正在解压并校验程序文件（" + doneFiles + " / " + totalFiles + "）…");
                            }
                        }
                    }
                }
                CleanupStaleFilesFromPreviousManifest(fullInstall, manifest, log);
                try
                {
                    var serManifest = new JavaScriptSerializer();
                    File.WriteAllText(
                        Path.Combine(fullInstall, "installed_manifest.json"),
                        serManifest.Serialize(manifest),
                        new UTF8Encoding(false));
                }
                catch { }
                log("已释放并校验程序文件共 " + manifest.Files.Count + " 项。");
            }
            else
            {
                // Fallback when running next to unpacked ZIP folder
                string srcRoot = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location) ?? AppDomain.CurrentDomain.BaseDirectory;
                CopyDirectoryFiltered(srcRoot, fullInstall);
                log("已从本地安装目录复制程序文件。");
            }

            // Keep the lightweight payload-free Uninstall.exe (~60 KB) extracted from the package;
            // only fall back to copying self when no standalone Uninstall.exe was deployed.
            string selfExe = Assembly.GetExecutingAssembly().Location;
            string uninstExe = Path.Combine(fullInstall, "Uninstall.exe");
            if (!File.Exists(uninstExe)
                && !string.Equals(Path.GetFullPath(selfExe), Path.GetFullPath(uninstExe), StringComparison.OrdinalIgnoreCase))
            {
                File.Copy(selfExe, uninstExe, true);
            }

            // Preserve existing external data_location.json on in-place upgrades (both silent and manual GUI);
            // only remove it when the user explicitly migrates config into `<InstallDir>\config`.
            string ptrFile = Path.Combine(fullInstall, "data_location.json");
            if (!keepDataLocation && !string.IsNullOrWhiteSpace(migrateFromDir) && File.Exists(ptrFile))
            {
                try { File.Delete(ptrFile); } catch { }
            }

            // Migrate existing config data if requested or upgrading from another directory
            if (!string.IsNullOrWhiteSpace(migrateFromDir))
            {
                string srcCfg = Path.GetFullPath(migrateFromDir.Trim());
                if (File.Exists(srcCfg) && string.Equals(Path.GetExtension(srcCfg), ".json", StringComparison.OrdinalIgnoreCase))
                {
                    srcCfg = Path.GetDirectoryName(srcCfg);
                }
                if (!string.IsNullOrEmpty(srcCfg) && Directory.Exists(srcCfg) &&
                    !string.Equals(srcCfg.TrimEnd('\\'), configDir.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
                {
                    int migratedCount = 0;
                    foreach (string jf in Directory.GetFiles(srcCfg, "*.json"))
                    {
                        string fn = Path.GetFileName(jf);
                        if (string.Equals(fn, "data_location.json", StringComparison.OrdinalIgnoreCase)) continue;
                        string dstCfgFile = Path.Combine(configDir, fn);
                        if (File.Exists(dstCfgFile) && string.Equals(fn, "config.json", StringComparison.OrdinalIgnoreCase))
                        {
                            try { File.Copy(dstCfgFile, dstCfgFile + ".bak", true); } catch { }
                        }
                        File.Copy(jf, dstCfgFile, true);
                        migratedCount++;
                    }
                    if (migratedCount > 0)
                        log("已从 " + srcCfg + " 迁移 " + migratedCount + " 个配置文件至 " + configDir);
                }
            }

            // Silently install bundled OpenType TeX math font (Latin Modern Math) per-user
            report(78, "正在配置 Latin Modern Math 开源数学字体…");
            InstallBundledMathFonts(fullInstall, log);

            // Bind Python runtime into runtime.json (preferring embedded `runtime\python*.exe` or venv `runtime\Scripts\python*.exe` first!)
            report(84, "正在绑定并自检运行环境…");
            bool envReady = false;
            string embeddedPy = Path.Combine(fullInstall, "runtime", "python.exe");
            string embeddedPyw = Path.Combine(fullInstall, "runtime", "pythonw.exe");
            string venvPy = Path.Combine(fullInstall, "runtime", "Scripts", "python.exe");
            string venvPyw = Path.Combine(fullInstall, "runtime", "Scripts", "pythonw.exe");

            bool usedEmbeddedRuntime = false;
            if (File.Exists(embeddedPyw) || File.Exists(embeddedPy))
            {
                usedEmbeddedRuntime = true;
                string usePy = File.Exists(embeddedPy) ? embeddedPy : embeddedPyw;
                string usePyw = File.Exists(embeddedPyw) ? embeddedPyw : embeddedPy;
                var ser = new JavaScriptSerializer();
                string rtJson = ser.Serialize(new Dictionary<string, string>
                {
                    { "python", usePy },
                    { "pythonw", usePyw }
                });
                File.WriteAllText(Path.Combine(fullInstall, "runtime.json"), rtJson, new UTF8Encoding(false));
                log("已启用内置独立 Python 运行时（离线免环境配置）：" + usePyw);
                envReady = HasRequiredDeps(usePy);
            }
            else if (File.Exists(venvPyw) || File.Exists(venvPy))
            {
                string usePy = File.Exists(venvPy) ? venvPy : venvPyw;
                string boundPy;
                envReady = EnsurePythonDependencies(usePy, fullInstall, log, out boundPy);
                string usePyw = Path.Combine(Path.GetDirectoryName(boundPy) ?? "", "pythonw.exe");
                if (!File.Exists(usePyw)) usePyw = boundPy;
                var ser = new JavaScriptSerializer();
                string rtJson = ser.Serialize(new Dictionary<string, string>
                {
                    { "python", boundPy },
                    { "pythonw", usePyw }
                });
                File.WriteAllText(Path.Combine(fullInstall, "runtime.json"), rtJson, new UTF8Encoding(false));
                log("已绑定独立虚拟环境 Python 运行时：" + usePyw);
            }
            else
            {
                string pyExe = FindPythonExe();
                if (!string.IsNullOrEmpty(pyExe))
                {
                    string boundPy;
                    envReady = EnsurePythonDependencies(pyExe, fullInstall, log, out boundPy);
                    string pywExe = Path.Combine(Path.GetDirectoryName(boundPy) ?? "", "pythonw.exe");
                    if (!File.Exists(pywExe)) pywExe = boundPy;
                    var ser = new JavaScriptSerializer();
                    string rtJson = ser.Serialize(new Dictionary<string, string>
                    {
                        { "python", boundPy },
                        { "pythonw", pywExe }
                    });
                    File.WriteAllText(Path.Combine(fullInstall, "runtime.json"), rtJson, new UTF8Encoding(false));
                    log("已绑定 Python 运行时：" + pywExe);
                }
                else
                {
                    log("错误：尚未检测到可用的 Python 3.10+ 环境（推荐使用免环境的 Standalone 独立版安装包）。");
                }
            }

            string launcherExe = Path.Combine(fullInstall, "WordTeX.exe");
            report(93, "正在创建快捷方式与系统集成…");
            string iconPath = Path.Combine(fullInstall, "docs", "assets", "wordtex-logo.ico");
            if (!File.Exists(iconPath)) iconPath = launcherExe;

            if (desktopShortcut)
            {
                string deskLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "WordTeX.lnk");
                CreateShortcut(deskLnk, launcherExe, fullInstall, iconPath, "WordTeX — Word LaTeX 公式输入助手");
                log("已创建桌面快捷方式。");
            }

            if (startMenuShortcut)
            {
                string programsDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "WordTeX");
                Directory.CreateDirectory(programsDir);
                CreateShortcut(Path.Combine(programsDir, "WordTeX.lnk"), launcherExe, fullInstall, iconPath, "WordTeX — Word LaTeX 公式输入助手");
                CreateShortcut(Path.Combine(programsDir, "卸载 WordTeX.lnk"), uninstExe, fullInstall, uninstExe, "卸载 WordTeX");
                log("已创建开始菜单快捷方式。");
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

            if (!envReady)
            {
                if (usedEmbeddedRuntime)
                {
                    throw new InvalidOperationException(
                        "内置独立运行环境自检未通过（PyQt5、pywin32、lxml 或 latex2mathml 加载失败或超时）。\n" +
                        "可能原因：杀毒软件拦截了刚解压的 DLL/PYD 文件，或磁盘空间不足/安装包损坏。\n" +
                        "请将安装目录加入杀软白名单后重新运行安装程序（推荐使用纯英文或短路径）。");
                }
                throw new InvalidOperationException(
                    "程序文件已部署，但 Python 3.10+ 运行环境或依赖包（PyQt5、pywin32、lxml、latex2mathml）未能自动就绪。\n" +
                    "注意：Python 3.14 可能尚无预编译 PyQt5 wheel。\n" +
                    "请检查网络后重试、改用 Python 3.12，或直接下载免 Python 独立版安装包。");
            }

            report(100, "安装完成！");
            log("安装完成！");

            if (launchNow && File.Exists(launcherExe))
            {
                Process.Start(new ProcessStartInfo
                {
                    FileName = launcherExe,
                    WorkingDirectory = fullInstall,
                    UseShellExecute = false
                });
            }
        }

        internal static void PerformUninstall(
            string installDir,
            bool purgeConfig,
            string backupConfigToDir,
            Action<string> log)
        {
            string fullInstall = !string.IsNullOrWhiteSpace(installDir)
                ? Path.GetFullPath(installDir.Trim())
                : (GetRecordedInstallDir() ?? Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location));

            log("正在准备卸载 WordTeX：" + fullInstall);
            StopRunningWordTeX(log);

            string localConfigDir = Path.Combine(fullInstall, "config");

            // Check custom migrated config dir if data_location.json exists
            string activeConfigDir = localConfigDir;
            string ptrFile = Path.Combine(fullInstall, "data_location.json");
            if (File.Exists(ptrFile))
            {
                try
                {
                    var ser = new JavaScriptSerializer();
                    var dict = ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(ptrFile, Encoding.UTF8));
                    if (dict != null && dict.ContainsKey("data_dir"))
                    {
                        string custom = Convert.ToString(dict["data_dir"]);
                        if (!string.IsNullOrEmpty(custom) && Directory.Exists(custom))
                            activeConfigDir = Path.GetFullPath(custom);
                    }
                }
                catch { }
            }

            if (!string.IsNullOrWhiteSpace(backupConfigToDir) && Directory.Exists(activeConfigDir))
            {
                string destBackup = Path.GetFullPath(backupConfigToDir.Trim());
                Directory.CreateDirectory(destBackup);
                foreach (string f in Directory.GetFiles(activeConfigDir, "*.json"))
                {
                    File.Copy(f, Path.Combine(destBackup, Path.GetFileName(f)), true);
                }
                log("已将配置数据备份迁移至：" + destBackup);
            }

            // Remove shortcuts
            try
            {
                string deskLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "WordTeX.lnk");
                if (File.Exists(deskLnk)) File.Delete(deskLnk);

                string startMenuFolder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "WordTeX");
                if (Directory.Exists(startMenuFolder)) Directory.Delete(startMenuFolder, true);
            }
            catch { }

            // Clean HKCU registry keys
            try
            {
                using (var runKey = Registry.CurrentUser.OpenSubKey(RegRunKey, true))
                {
                    if (runKey != null)
                    {
                        runKey.DeleteValue(AppName, false);
                    }
                }
                Registry.CurrentUser.DeleteSubKeyTree(RegUninstallKey, false);
                Registry.CurrentUser.DeleteSubKeyTree(RegAppKey, false);
            }
            catch { }

            // Delete program files while respecting purgeConfig and protecting external/git directories
            if (Directory.Exists(fullInstall))
            {
                bool isGitRepo = Directory.Exists(Path.Combine(fullInstall, ".git"))
                    || File.Exists(Path.Combine(fullInstall, ".git"));
                if (isGitRepo)
                {
                    log("检测到源代码仓库目录（.git），已跳过目录文件删除以防误删开发代码。");
                }
                else
                {
                    string normFullInstall = Path.GetFullPath(fullInstall)
                        .TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)
                        + Path.DirectorySeparatorChar;
                    string normLocalCfg = Path.GetFullPath(localConfigDir)
                        .TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
                    string normActiveCfg = Path.GetFullPath(activeConfigDir)
                        .TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
                    bool activeCfgIsLocal = string.Equals(normActiveCfg, normLocalCfg, StringComparison.OrdinalIgnoreCase);

                    string selfExe = Path.GetFullPath(Assembly.GetExecutingAssembly().Location);
                    bool isSelfInsideInstall = selfExe.StartsWith(normFullInstall, StringComparison.OrdinalIgnoreCase);
                    bool isDedicatedInstall = File.Exists(Path.Combine(fullInstall, "WordTeX.pyw"))
                        || File.Exists(Path.Combine(fullInstall, "installed_manifest.json"));

                    foreach (string subDir in Directory.GetDirectories(fullInstall))
                    {
                        if (!purgeConfig && string.Equals(Path.GetFileName(subDir), "config", StringComparison.OrdinalIgnoreCase))
                            continue;
                        try { Directory.Delete(subDir, true); } catch { }
                    }

                    foreach (string file in Directory.GetFiles(fullInstall))
                    {
                        if (string.Equals(Path.GetFullPath(file), selfExe, StringComparison.OrdinalIgnoreCase))
                            continue;
                        try { File.Delete(file); } catch { }
                    }

                    if (purgeConfig && Directory.Exists(activeConfigDir))
                    {
                        if (activeCfgIsLocal)
                        {
                            try { Directory.Delete(activeConfigDir, true); } catch { }
                        }
                        else
                        {
                            // External migrated folder (e.g. OneDrive): delete only WordTeX's own files, never unrelated user data
                            foreach (string ownName in new[] { "config.json", "usage.json", "wordtex-logo.ico" })
                            {
                                string ownPath = Path.Combine(activeConfigDir, ownName);
                                if (File.Exists(ownPath))
                                {
                                    try { File.Delete(ownPath); } catch { }
                                }
                            }
                            try
                            {
                                if (!Directory.EnumerateFileSystemEntries(activeConfigDir).Any())
                                    Directory.Delete(activeConfigDir, false);
                            }
                            catch { }
                            log("已仅清理外部迁移目录中的 WordTeX 配置文件（保留其他无关文件）。");
                        }
                    }

                    // Schedule deferred self-delete of Uninstall.exe via PowerShell + env vars so
                    // paths with &, %, !, ^, (), spaces, or Chinese characters never break parsing.
                    if (isSelfInsideInstall)
                    {
                        string rmDirPs = (purgeConfig && isDedicatedInstall)
                            ? "Remove-Item -LiteralPath $env:WTX_INSTALL_DIR -Recurse -Force -ErrorAction SilentlyContinue"
                            : "if ((Test-Path -LiteralPath $env:WTX_INSTALL_DIR) -and -not (Get-ChildItem -LiteralPath $env:WTX_INSTALL_DIR -Force -ErrorAction SilentlyContinue)) { Remove-Item -LiteralPath $env:WTX_INSTALL_DIR -Force -ErrorAction SilentlyContinue }";
                        string psCmd =
                            "for ($i = 0; $i -lt 30 -and (Test-Path -LiteralPath $env:WTX_SELF_EXE); $i++) { " +
                            "Start-Sleep -Milliseconds 500; " +
                            "Remove-Item -LiteralPath $env:WTX_SELF_EXE -Force -ErrorAction SilentlyContinue }; " +
                            rmDirPs;
                        var delPsi = new ProcessStartInfo
                        {
                            FileName = "powershell.exe",
                            Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -Command \"" + psCmd + "\"",
                            WorkingDirectory = Path.GetTempPath(),
                            UseShellExecute = false,
                            CreateNoWindow = true
                        };
                        delPsi.EnvironmentVariables["WTX_SELF_EXE"] = selfExe;
                        delPsi.EnvironmentVariables["WTX_INSTALL_DIR"] = fullInstall;
                        Process.Start(delPsi);
                    }
                    else if (purgeConfig && isDedicatedInstall)
                    {
                        try { Directory.Delete(fullInstall, true); } catch { }
                    }
                }
            }

            log(purgeConfig ? "WordTeX 程序与配置数据已全部卸载清理。" : "WordTeX 程序已卸载（配置数据已安全保留）。");
        }

        private static void CopyDirectoryFiltered(string sourceDir, string destDir)
        {
            Directory.CreateDirectory(destDir);
            foreach (string file in Directory.GetFiles(sourceDir))
            {
                string name = Path.GetFileName(file);
                if (name.EndsWith(".pdb", StringComparison.OrdinalIgnoreCase)) continue;
                string dst = Path.Combine(destDir, name);
                if (!string.Equals(Path.GetFullPath(file), Path.GetFullPath(dst), StringComparison.OrdinalIgnoreCase))
                {
                    RemoveIfCaseMismatch(dst);
                    File.Copy(file, dst, true);
                }
            }
            foreach (string dir in Directory.GetDirectories(sourceDir))
            {
                string dname = Path.GetFileName(dir);
                if (dname == ".git" || dname == "__pycache__" || dname == ".pytest_cache" || dname == "dist" || dname == "bin")
                    continue;
                CopyDirectoryFiltered(dir, Path.Combine(destDir, dname));
            }
        }

        private static void CreateShortcut(string shortcutPath, string targetPath, string workDir, string iconPath, string desc)
        {
            try
            {
                Type shellType = Type.GetTypeFromProgID("WScript.Shell");
                if (shellType == null) return;
                dynamic shell = Activator.CreateInstance(shellType);
                dynamic lnk = shell.CreateShortcut(shortcutPath);
                lnk.TargetPath = targetPath;
                lnk.WorkingDirectory = workDir;
                if (!string.IsNullOrEmpty(iconPath) && File.Exists(iconPath))
                    lnk.IconLocation = iconPath;
                lnk.Description = desc;
                lnk.Save();
            }
            catch { }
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
            _version = (manifest != null && !string.IsNullOrEmpty(manifest.Version)) ? manifest.Version : "0.3.1";
            _isStandalone = manifest != null && manifest.Files != null &&
                manifest.Files.Any(f => string.Equals((f.Path ?? "").Replace('\\', '/'), "runtime/pythonw.exe", StringComparison.OrdinalIgnoreCase));
            _uninstallTargetDir = SetupCore.GetRecordedInstallDir()
                ?? Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location)
                ?? "";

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
                            if (!chosen.EndsWith("WordTeX", StringComparison.OrdinalIgnoreCase))
                                chosen = Path.Combine(chosen, "WordTeX");
                            _txtInstallDir.ValueText = chosen;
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
                _chkAutostart = new ModernCheckBox { Text = "开机自动启动", Checked = true, Palette = _p, BoxPx = S(15), GapPx = S(8), Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular) };
                _chkLaunch = new ModernCheckBox { Text = "安装完成后启动", Checked = true, Palette = _p, BoxPx = S(15), GapPx = S(8), Font = GfxUtil.PxFont(S(12.5f), FontStyle.Regular) };
                _pageMain.Controls.AddRange(new Control[] { _chkDesktop, _chkStartMenu, _chkAutostart, _chkLaunch });

                string legacyCfg = SetupCore.DetectLegacyConfigSource(defaultDir);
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
                    }
                }
            }
            catch { }
            _lblSpaceHint.Text = req + avail + " · 配置存放在安装目录 config 中";
            _lblSpaceHint.ForeColor = low ? _p.Warning : _p.TextMuted;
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

        private async void BeginInstall()
        {
            string target = (_txtInstallDir.ValueText ?? "").Trim();
            if (string.IsNullOrEmpty(target))
            {
                _customExpanded = true;
                _btnCustomToggle.Text = "收起选项 \u25B4";
                ApplyLayout();
                _txtInstallDir.Inner.Focus();
                return;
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

            string mig = (_txtMigrateDir.ValueText ?? "").Trim();
            bool desk = _chkDesktop.Checked;
            bool menu = _chkStartMenu.Checked;
            bool auto = _chkAutostart.Checked;
            _wantLaunchAfterInstall = _chkLaunch.Checked;

            ShowStep(1);
            UpdateProgress(2, "正在准备…");

            try
            {
                await Task.Run(() => SetupCore.PerformInstall(target, mig, desk, menu, auto, false, AppendLog, false, UpdateProgress));
                _doneSub.Text = target;
                _btnDonePrimary.Text = _wantLaunchAfterInstall ? "立即启动" : "完成";
                _btnDoneSecondary.Visible = _wantLaunchAfterInstall;
                ShowStep(2);
            }
            catch (Exception ex)
            {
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
            _logExpanded = false;
            _btnLogToggle.Text = "详细信息 \u25B8";

            bool purge = _uninstallPurge;
            string backup = (_txtBackupDir.ValueText ?? "").Trim();
            string target = _uninstallTargetDir;

            ShowStep(1);
            UpdateProgress(20, "正在停止进程…");

            try
            {
                await Task.Run(() =>
                {
                    UpdateProgress(55, "正在移除文件…");
                    SetupCore.PerformUninstall(target, purge, backup, AppendLog);
                    UpdateProgress(100, "卸载完成");
                });
                _doneSub.Text = purge ? "程序与配置文件均已清除" : "程序已移除，配置文件已保留";
                ShowStep(2);
            }
            catch (Exception ex)
            {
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
                try
                {
                    if (isUninstall)
                    {
                        SetupCore.PerformUninstall(argInstallDir, purgeConfig, argBackupTo, Console.WriteLine);
                    }
                    else
                    {
                        string target = !string.IsNullOrEmpty(argInstallDir) ? argInstallDir : SetupCore.GetDefaultInstallDir();
                        SetupCore.PerformInstall(target, argMigrateFrom, !noShortcuts, !noShortcuts, !noAutostart, !noLaunch, Console.WriteLine, keepDataLocation);
                    }
                    return 0;
                }
                catch (Exception ex)
                {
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
