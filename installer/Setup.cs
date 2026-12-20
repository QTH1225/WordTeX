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
            bool keepDataLocation = false)
        {
            string fullInstall = Path.GetFullPath(installDir.Trim());
            string configDir = Path.Combine(fullInstall, "config");
            log("目标安装路径：" + fullInstall);
            log("本地配置目录：" + configDir);

            StopRunningWordTeX(log);
            Directory.CreateDirectory(fullInstall);
            Directory.CreateDirectory(configDir);

            var manifest = LoadEmbeddedManifest();
            string version = (manifest != null && !string.IsNullOrEmpty(manifest.Version)) ? manifest.Version : "0.3.0";

            if (manifest != null && manifest.Files != null)
            {
                var asm = Assembly.GetExecutingAssembly();
                var expectedHashes = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var e in manifest.Files)
                {
                    if (!string.IsNullOrEmpty(e.Path) && !string.IsNullOrEmpty(e.Sha256))
                        expectedHashes[e.Path.Replace('\\', '/')] = e.Sha256.Trim().ToLowerInvariant();
                }

                using (var zipStream = asm.GetManifestResourceStream("WordTeX.Payload.zip"))
                {
                    if (zipStream != null)
                    {
                        using (var archive = new ZipArchive(zipStream, ZipArchiveMode.Read))
                        {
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
            InstallBundledMathFonts(fullInstall, log);

            // Bind Python runtime into runtime.json (preferring embedded `runtime\python*.exe` or venv `runtime\Scripts\python*.exe` first!)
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

    internal sealed class InstallForm : Form
    {
        private readonly bool _uninstallMode;
        private readonly bool _dark;
        private TextBox _txtInstallDir;
        private Label _lblConfigPreview;
        private TextBox _txtMigrateDir;
        private CheckBox _chkDesktop;
        private CheckBox _chkStartMenu;
        private CheckBox _chkAutostart;
        private CheckBox _chkLaunch;
        private CheckBox _chkPurgeConfig;
        private TextBox _txtLog;
        private Button _btnPrimary;
        private Button _btnCancel;

        internal InstallForm(bool uninstallMode)
        {
            _uninstallMode = uninstallMode;
            _dark = DwmTheme.IsSystemDark();

            Text = uninstallMode ? "卸载 WordTeX" : "WordTeX 安装与配置迁移向导";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(560, uninstallMode ? 390 : 475);
            Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular);

            try
            {
                Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
            }
            catch { }

            Color bg = _dark ? Color.FromArgb(22, 22, 22) : Color.White;
            Color card = _dark ? Color.FromArgb(30, 30, 30) : Color.FromArgb(248, 248, 248);
            Color fg = _dark ? Color.FromArgb(242, 242, 242) : Color.FromArgb(17, 17, 17);
            Color muted = _dark ? Color.FromArgb(150, 150, 150) : Color.FromArgb(110, 110, 110);
            Color border = _dark ? Color.FromArgb(72, 72, 72) : Color.FromArgb(20, 20, 20);

            BackColor = bg;
            ForeColor = fg;
            HandleCreated += (s, e) => DwmTheme.ApplyWindowFrame(this, _dark);

            var lblHeader = new Label
            {
                Text = uninstallMode ? "卸载 WordTeX" : "WordTeX — TeX your Word",
                Font = new Font("Microsoft YaHei UI", 14f, FontStyle.Bold),
                ForeColor = fg,
                Location = new Point(24, 18),
                AutoSize = true
            };
            Controls.Add(lblHeader);

            var lblSub = new Label
            {
                Text = uninstallMode
                    ? "卸载程序并清理快捷方式与开机启动项，可自由选择保留、备份或彻底清理配置数据。"
                    : "选择安装路径（配置文件将直接存放在安装路径下的 config 目录中，支持自由迁移）。",
                ForeColor = muted,
                Location = new Point(26, 48),
                Size = new Size(510, 24)
            };
            Controls.Add(lblSub);

            if (!uninstallMode)
            {
                BuildInstallControls(card, fg, muted, border);
            }
            else
            {
                BuildUninstallControls(card, fg, muted, border);
            }
        }

        private void BuildInstallControls(Color card, Color fg, Color muted, Color border)
        {
            string defaultDir = SetupCore.GetDefaultInstallDir();

            Controls.Add(new Label
            {
                Text = "安装路径：",
                Location = new Point(26, 82),
                AutoSize = true
            });

            _txtInstallDir = new TextBox
            {
                Text = defaultDir,
                Location = new Point(26, 105),
                Size = new Size(422, 27),
                BackColor = card,
                ForeColor = fg,
                BorderStyle = BorderStyle.FixedSingle
            };
            _txtInstallDir.TextChanged += (s, e) => UpdateConfigPreview();
            Controls.Add(_txtInstallDir);

            var btnBrowseInstall = MakeButton("浏览...", new Point(456, 103), new Size(78, 28), false, card, fg, border);
            btnBrowseInstall.Click += (s, e) =>
            {
                using (var dlg = new FolderBrowserDialog { Description = "选择 WordTeX 安装目录", SelectedPath = _txtInstallDir.Text })
                {
                    if (dlg.ShowDialog(this) == DialogResult.OK)
                    {
                        string chosen = dlg.SelectedPath;
                        if (!chosen.EndsWith("WordTeX", StringComparison.OrdinalIgnoreCase))
                            chosen = Path.Combine(chosen, "WordTeX");
                        _txtInstallDir.Text = chosen;
                    }
                }
            };
            Controls.Add(btnBrowseInstall);

            _lblConfigPreview = new Label
            {
                Location = new Point(26, 136),
                Size = new Size(508, 20),
                ForeColor = muted
            };
            Controls.Add(_lblConfigPreview);
            UpdateConfigPreview();

            Controls.Add(new Label
            {
                Text = "迁移已有配置目录（可选，留空则使用新配置或保留目录内现有配置）：",
                Location = new Point(26, 164),
                AutoSize = true
            });

            _txtMigrateDir = new TextBox
            {
                Text = SetupCore.DetectLegacyConfigSource(defaultDir),
                Location = new Point(26, 187),
                Size = new Size(422, 27),
                BackColor = card,
                ForeColor = fg,
                BorderStyle = BorderStyle.FixedSingle
            };
            Controls.Add(_txtMigrateDir);

            var btnBrowseMigrate = MakeButton("选择...", new Point(456, 185), new Size(78, 28), false, card, fg, border);
            btnBrowseMigrate.Click += (s, e) =>
            {
                using (var dlg = new FolderBrowserDialog { Description = "选择包含 config.json 的旧配置目录" })
                {
                    if (dlg.ShowDialog(this) == DialogResult.OK)
                        _txtMigrateDir.Text = dlg.SelectedPath;
                }
            };
            Controls.Add(btnBrowseMigrate);

            _chkDesktop = new CheckBox { Text = "创建桌面快捷方式", Checked = true, Location = new Point(28, 226), AutoSize = true };
            _chkStartMenu = new CheckBox { Text = "创建开始菜单快捷方式", Checked = true, Location = new Point(260, 226), AutoSize = true };
            _chkAutostart = new CheckBox { Text = "开机自动启动（静默常驻托盘）", Checked = true, Location = new Point(28, 254), AutoSize = true };
            _chkLaunch = new CheckBox { Text = "安装完成后立即启动 WordTeX", Checked = true, Location = new Point(260, 254), AutoSize = true };
            Controls.AddRange(new Control[] { _chkDesktop, _chkStartMenu, _chkAutostart, _chkLaunch });

            _txtLog = new TextBox
            {
                Multiline = true,
                ReadOnly = true,
                ScrollBars = ScrollBars.Vertical,
                Location = new Point(26, 290),
                Size = new Size(508, 122),
                BackColor = card,
                ForeColor = fg,
                BorderStyle = BorderStyle.FixedSingle,
                Text = "准备就绪。点击“开始安装”即可部署 WordTeX。"
            };
            Controls.Add(_txtLog);

            _btnCancel = MakeButton("取消", new Point(342, 426), new Size(88, 34), false, card, fg, border);
            _btnCancel.Click += (s, e) => Close();
            Controls.Add(_btnCancel);

            _btnPrimary = MakeButton("开始安装", new Point(438, 426), new Size(96, 34), true, card, fg, border);
            _btnPrimary.Click += async (s, e) => await RunInstallAsync();
            Controls.Add(_btnPrimary);
        }

        private void BuildUninstallControls(Color card, Color fg, Color muted, Color border)
        {
            string instDir = SetupCore.GetRecordedInstallDir()
                ?? Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location)
                ?? "";

            Controls.Add(new Label
            {
                Text = "当前安装目录：" + instDir,
                Location = new Point(26, 84),
                Size = new Size(508, 22),
                ForeColor = fg
            });

            Controls.Add(new Label
            {
                Text = "卸载前备份配置数据至其他目录（可选）：",
                Location = new Point(26, 114),
                AutoSize = true
            });

            _txtMigrateDir = new TextBox
            {
                Text = "",
                Location = new Point(26, 137),
                Size = new Size(422, 27),
                BackColor = card,
                ForeColor = fg,
                BorderStyle = BorderStyle.FixedSingle
            };
            Controls.Add(_txtMigrateDir);

            var btnBrowseBackup = MakeButton("选择...", new Point(456, 135), new Size(78, 28), false, card, fg, border);
            btnBrowseBackup.Click += (s, e) =>
            {
                using (var dlg = new FolderBrowserDialog { Description = "选择配置备份导出目录" })
                {
                    if (dlg.ShowDialog(this) == DialogResult.OK)
                        _txtMigrateDir.Text = dlg.SelectedPath;
                }
            };
            Controls.Add(btnBrowseBackup);

            _chkPurgeConfig = new CheckBox
            {
                Text = "同时彻底删除安装目录下的 config 配置文件与自定义宏",
                Checked = false,
                Location = new Point(28, 176),
                AutoSize = true
            };
            Controls.Add(_chkPurgeConfig);

            _txtLog = new TextBox
            {
                Multiline = true,
                ReadOnly = true,
                ScrollBars = ScrollBars.Vertical,
                Location = new Point(26, 210),
                Size = new Size(508, 118),
                BackColor = card,
                ForeColor = fg,
                BorderStyle = BorderStyle.FixedSingle,
                Text = "点击“确认卸载”将停止后台托盘并移除程序。"
            };
            Controls.Add(_txtLog);

            _btnCancel = MakeButton("取消", new Point(342, 342), new Size(88, 34), false, card, fg, border);
            _btnCancel.Click += (s, e) => Close();
            Controls.Add(_btnCancel);

            _btnPrimary = MakeButton("确认卸载", new Point(438, 342), new Size(96, 34), true, card, fg, border);
            _btnPrimary.Click += async (s, e) => await RunUninstallAsync(instDir);
            Controls.Add(_btnPrimary);
        }

        private void UpdateConfigPreview()
        {
            string baseDir = (_txtInstallDir.Text ?? "").Trim();
            _lblConfigPreview.Text = string.IsNullOrEmpty(baseDir)
                ? "配置存放目录：请选择安装路径"
                : ("配置存放目录：" + Path.Combine(baseDir, "config") + " （随安装目录本地存储）");
        }

        private Button MakeButton(string text, Point loc, Size sz, bool primary, Color card, Color fg, Color border)
        {
            var btn = new Button
            {
                Text = text,
                Location = loc,
                Size = sz,
                FlatStyle = FlatStyle.Flat,
                UseVisualStyleBackColor = false,
                Cursor = Cursors.Hand
            };
            btn.FlatAppearance.BorderSize = 1;
            if (primary)
            {
                btn.BackColor = _dark ? Color.FromArgb(240, 240, 240) : Color.FromArgb(17, 17, 17);
                btn.ForeColor = _dark ? Color.FromArgb(17, 17, 17) : Color.White;
                btn.FlatAppearance.BorderColor = btn.BackColor;
            }
            else
            {
                btn.BackColor = card;
                btn.ForeColor = fg;
                btn.FlatAppearance.BorderColor = border;
            }
            return btn;
        }

        private void AppendLog(string line)
        {
            if (InvokeRequired)
            {
                BeginInvoke(new Action<string>(AppendLog), line);
                return;
            }
            _txtLog.AppendText(Environment.NewLine + line);
        }

        private async Task RunInstallAsync()
        {
            string target = (_txtInstallDir.Text ?? "").Trim();
            if (string.IsNullOrEmpty(target))
            {
                MessageBox.Show(this, "请先指定有效的安装路径。", "提示", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            _btnPrimary.Enabled = false;
            _txtLog.Text = "开始安装 WordTeX ...";
            string mig = (_txtMigrateDir.Text ?? "").Trim();
            bool desk = _chkDesktop.Checked;
            bool menu = _chkStartMenu.Checked;
            bool auto = _chkAutostart.Checked;
            bool launch = _chkLaunch.Checked;

            try
            {
                await Task.Run(() => SetupCore.PerformInstall(target, mig, desk, menu, auto, launch, AppendLog));
                MessageBox.Show(this, "WordTeX 已安装至：\n" + target + "\n\n配置文件位于：\n" + Path.Combine(target, "config"), "安装成功", MessageBoxButtons.OK, MessageBoxIcon.Information);
                Close();
            }
            catch (Exception ex)
            {
                AppendLog("错误：" + ex.Message);
                MessageBox.Show(this, "安装过程中发生错误：\n" + ex.Message, "安装失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
                _btnPrimary.Enabled = true;
            }
        }

        private async Task RunUninstallAsync(string instDir)
        {
            _btnPrimary.Enabled = false;
            bool purge = _chkPurgeConfig.Checked;
            string backup = (_txtMigrateDir.Text ?? "").Trim();

            try
            {
                await Task.Run(() => SetupCore.PerformUninstall(instDir, purge, backup, AppendLog));
                MessageBox.Show(this, "WordTeX 已完成卸载。", "卸载完成", MessageBoxButtons.OK, MessageBoxIcon.Information);
                Close();
            }
            catch (Exception ex)
            {
                AppendLog("错误：" + ex.Message);
                MessageBox.Show(this, "卸载过程中发生错误：\n" + ex.Message, "卸载失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
                _btnPrimary.Enabled = true;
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
