using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32.SafeHandles;

namespace WordTeXSetup
{
    public sealed class PayloadEntry
    {
        public string Path { get; set; }
        public string Sha256 { get; set; }
    }

    public sealed class PayloadManifest
    {
        public string Version { get; set; }
        public List<PayloadEntry> Files { get; set; }
    }

    public sealed class SwitchUnit
    {
        public string Rel { get; set; }
        public bool IsDir { get; set; }
        public bool HadOld { get; set; }
        public bool HasNew { get; set; }
    }

    public enum InstallTargetKind
    {
        Available,      // missing, empty, or only holds config kept by an earlier uninstall
        ExistingWordTeX,
        SourceRepository,
        Foreign
    }

    /// <summary>Another installer or uninstaller is working on the same directory.</summary>
    public sealed class InstallBusyException : Exception
    {
        public InstallBusyException(string message) : base(message) { }
    }

    /// <summary>
    /// Shortcut files through the Unicode shell interface. WScript.Shell converts paths to the ANSI code
    /// page and fails for names it cannot represent, e.g. Chinese ones on an English Windows.
    /// </summary>
    public static class ShellShortcut
    {
        [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
        private class ShellLink { }

        // Only the methods up to the last one used; their order is the COM vtable order
        [ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IShellLinkW
        {
            void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int size, IntPtr findData, uint flags);
            void GetIDList(out IntPtr idList);
            void SetIDList(IntPtr idList);
            void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int size);
            void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
            void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int size);
            void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
            void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int size);
            void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
            void GetHotkey(out short hotkey);
            void SetHotkey(short hotkey);
            void GetShowCmd(out int showCmd);
            void SetShowCmd(int showCmd);
            void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder icon, int size, out int index);
            void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string icon, int index);
            void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
            void Resolve(IntPtr window, uint flags);
            void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
        }

        public static void Create(string shortcutPath, string target, string workDir, string icon, string description)
        {
            object obj = new ShellLink();
            try
            {
                var link = (IShellLinkW)obj;
                link.SetPath(target);
                link.SetWorkingDirectory(workDir);
                if (!string.IsNullOrEmpty(icon) && File.Exists(icon)) link.SetIconLocation(icon, 0);
                link.SetDescription(description);
                ((IPersistFile)obj).Save(shortcutPath, true);
            }
            finally { Marshal.ReleaseComObject(obj); }
        }

        /// <summary>Target path of an existing shortcut, or "" when it has none.</summary>
        public static string GetTarget(string shortcutPath)
        {
            object obj = new ShellLink();
            try
            {
                ((IPersistFile)obj).Load(shortcutPath, 0);
                var path = new StringBuilder(1024);
                ((IShellLinkW)obj).GetPath(path, path.Capacity, IntPtr.Zero, 0);
                return path.ToString();
            }
            finally { Marshal.ReleaseComObject(obj); }
        }
    }

    /// <summary>
    /// File-only part of install / upgrade / uninstall: no registry, process, or UI access, so every
    /// operation can be tested against a temporary directory. Nothing here follows directory links.
    /// Public because scripts/install.ps1 and the tests load this file with Add-Type.
    /// </summary>
    public static class InstallFiles
    {
        public const string ManifestName = "installed_manifest.json";
        public const string PointerName = "data_location.json";
        // Short fixed names inside the install dir: same volume for atomic renames, few extra
        // characters towards MAX_PATH, and recoverable by the next run after a power loss.
        public const string StageName = ".wtx-new";
        public const string BackupName = ".wtx-old";
        public const string JournalName = ".wtx-switch.json";

        public static int MoveAttempts = 40;
        public static int MoveDelayMs = 250;

        // Exit code and longest wait of runs without a window when the directory is locked
        public const int ExitBusy = 2;
        public const int SilentLockWaitMs = 30000;

        private static readonly string[] OwnedDirs = { "wordtex", "runtime" };

        // Names shipped by 0.3.x (0.3.0 wrote no manifest at all, and a 0.3.0 -> 0.3.1 upgrade left
        // the 0.3.0 demo assets behind without recording them).
        private static readonly string[] KnownFiles =
        {
            "WordTeX.exe", "Uninstall.exe", "WordTeX.Setup.exe", "WordTeX.pyw", "run_WordTeX.bat",
            "Install.cmd", "Uninstall.cmd", "scripts/install.ps1", "installer/InstallFiles.cs", "runtime.json", ManifestName,
            "docs/assets/popup-preview.png", "docs/assets/popup-xref.png",
            "docs/assets/settings-about.png", "docs/assets/settings-general.png",
            "docs/assets/settings-macros.png", "docs/assets/settings-shortcuts.png",
            "docs/assets/settings-typography.png", "docs/assets/sponsor-qr.jpg",
            "docs/assets/wordtex-cover-16x9.png", "docs/assets/wordtex-cover-4x3.png",
            "docs/assets/wordtex-demo.gif", "docs/assets/wordtex-demo.mp4",
            "docs/assets/wordtex-logo.ico", "docs/assets/wordtex-logo.png"
        };

        // Shipped too, but generic enough that they are only trusted when no manifest exists.
        private static readonly string[] KnownGenericFiles =
        {
            "README.md", "LICENSE", "requirements.txt", "pyproject.toml"
        };

        private static readonly string[] OwnConfigPatterns =
        {
            "config.json", "config.json.bak*", "usage.json", "usage.json.bak*",
            "wordtex-logo.ico", "wordtex.log", "wordtex.log.*", "wordtex_launch.log", ".wtx_probe_*"
        };

        // ---- Paths ---------------------------------------------------------------------------

        public static string NormalizeDir(string path)
        {
            string full = Path.GetFullPath(path.Trim());
            string root = Path.GetPathRoot(full);
            return string.Equals(full, root, StringComparison.OrdinalIgnoreCase)
                ? full
                : full.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        }

        public static bool SamePath(string a, string b)
        {
            try { return string.Equals(NormalizeDir(a), NormalizeDir(b), StringComparison.OrdinalIgnoreCase); }
            catch { return false; }
        }

        public static bool IsInside(string path, string dir)
        {
            string prefix = NormalizeDir(dir).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            return Path.GetFullPath(path).StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
        }

        public static string ResolveUnder(string root, string rel)
        {
            // Checked right here rather than through IsInside, so that static analysis can follow it too
            string prefix = NormalizeDir(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            string full = Path.GetFullPath(Path.Combine(root, rel.Replace('/', Path.DirectorySeparatorChar)));
            if (!full.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("安装清单包含越界路径：" + rel);
            return full;
        }

        /// <summary>
        /// Used by the scripts instead of Get-FileHash, which Windows PowerShell 5.1 cannot find when it
        /// inherits the module path of PowerShell 7 (e.g. Install.cmd started from a pwsh terminal).
        /// </summary>
        public static string Sha256Hex(string path)
        {
            using (var sha = SHA256.Create())
            using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
                return string.Concat(sha.ComputeHash(fs).Select(b => b.ToString("x2")));
        }

        private static string RelativeTo(string root, string full)
        {
            string prefix = NormalizeDir(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            return Path.GetFullPath(full).Substring(prefix.Length).Replace('\\', '/');
        }

        public static bool IsLink(string path)
        {
            try { return (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0; }
            catch { return false; }
        }

        private static bool HasLinkedParent(string root, string full)
        {
            string dir = Path.GetDirectoryName(full);
            while (!string.IsNullOrEmpty(dir) && IsInside(dir, root))
            {
                if (IsLink(dir)) return true;
                dir = Path.GetDirectoryName(dir);
            }
            return false;
        }

        private static bool IsProtected(string rel)
        {
            return rel.StartsWith("config/", StringComparison.OrdinalIgnoreCase)
                || string.Equals(rel, "config", StringComparison.OrdinalIgnoreCase)
                || string.Equals(rel, PointerName, StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsUnder(string rel, string topDir)
        {
            return rel.StartsWith(topDir + "/", StringComparison.OrdinalIgnoreCase);
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern SafeFileHandle CreateFileW(
            string name, uint access, FileShare share, IntPtr security, FileMode mode, uint flags, IntPtr template);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern uint GetFinalPathNameByHandleW(SafeFileHandle file, StringBuilder path, uint size, uint flags);

        /// <summary>
        /// One spelling for a location that is reachable by several: junctions, short names, substituted
        /// drives. The part that does not exist yet is kept as it is. For comparisons only.
        /// </summary>
        private static string RealPath(string path)
        {
            string full = NormalizeDir(path);
            string rest = "";
            for (string p = full; !string.IsNullOrEmpty(p); p = Path.GetDirectoryName(p))
            {
                if (Directory.Exists(p) || File.Exists(p))
                {
                    // FILE_FLAG_BACKUP_SEMANTICS is needed to open directories
                    using (var handle = CreateFileW(p, 0, FileShare.ReadWrite | FileShare.Delete, IntPtr.Zero, FileMode.Open, 0x02000000, IntPtr.Zero))
                    {
                        var real = new StringBuilder(32768);
                        if (handle.IsInvalid || GetFinalPathNameByHandleW(handle, real, (uint)real.Capacity, 0) == 0) return full;
                        return real.ToString().TrimEnd('\\') + rest;
                    }
                }
                rest = "\\" + Path.GetFileName(p) + rest;
            }
            return full;
        }

        private static bool SameRealPath(string a, string b)
        {
            return SamePath(a, b) || string.Equals(RealPath(a), RealPath(b), StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsReallyInside(string path, string dir)
        {
            return IsInside(path, dir) || RealPath(path).StartsWith(RealPath(dir) + "\\", StringComparison.OrdinalIgnoreCase);
        }

        // ---- One installer per directory -------------------------------------------------------

        /// <summary>
        /// Taken by install, upgrade and uninstall for as long as they change <paramref name="root"/>.
        /// Whoever creates the named object holds the lock. Windows removes it with the last handle, so a
        /// crash leaves nothing behind, and child processes do not inherit the handle.
        /// </summary>
        public static IDisposable AcquireLock(string root, int waitMs)
        {
            string dir = NormalizeDir(root);
            string name;
            using (var sha = SHA256.Create())
                name = @"Global\WordTeX-Setup-" + string.Concat(
                    sha.ComputeHash(Encoding.UTF8.GetBytes(RealPath(dir).ToUpperInvariant())).Select(b => b.ToString("x2")));
            for (int waited = 0; ; waited += 200)
            {
                try
                {
                    bool created;
                    var handle = new Mutex(false, name, out created);
                    if (created) return handle;
                    handle.Dispose();
                }
                catch (UnauthorizedAccessException) { } // held by another Windows user
                if (waited >= waitMs)
                    throw new InstallBusyException("另一个 WordTeX 安装或卸载程序正在处理该目录，请等它完成后重试：" + dir);
                Thread.Sleep(200);
            }
        }

        // ---- Running copies --------------------------------------------------------------------

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CommandLineToArgvW(string commandLine, out int count);

        [DllImport("kernel32.dll")]
        private static extern IntPtr LocalFree(IntPtr memory);

        /// <summary>Script file a Python command line runs, or null (-m, -c, interactive).</summary>
        private static string PythonScript(string commandLine)
        {
            if (string.IsNullOrWhiteSpace(commandLine)) return null;
            int count;
            IntPtr list = CommandLineToArgvW(commandLine, out count);
            if (list == IntPtr.Zero) return null;
            var args = new List<string>();
            try
            {
                for (int i = 0; i < count; i++)
                    args.Add(Marshal.PtrToStringUni(Marshal.ReadIntPtr(list, i * IntPtr.Size)));
            }
            finally { LocalFree(list); }

            for (int i = 1; i < args.Count; i++)
            {
                string arg = args[i];
                if (!arg.StartsWith("-")) return arg;
                if (arg.StartsWith("--"))
                {
                    if (arg == "--check-hash-based-pycs") i++;
                    continue;
                }
                // The first of these letters takes the rest of the argument, or else the next one, as its value
                int option = arg.IndexOfAny(new[] { 'm', 'c', 'W', 'X' });
                if (arg == "-" || (option > 0 && (arg[option] == 'm' || arg[option] == 'c'))) return null;
                if (option == arg.Length - 1) i++;
            }
            return null;
        }

        /// <summary>
        /// Whether a process is the WordTeX installed at <paramref name="root"/>: its launcher, or any
        /// Python (also one outside the directory) that runs its WordTeX.pyw. An editor that merely has
        /// the file open, and other copies of WordTeX, do not count.
        /// </summary>
        public static bool IsRunningFrom(string root, string processName, string exePath, string commandLine)
        {
            try
            {
                if (string.Equals(processName, "WordTeX.exe", StringComparison.OrdinalIgnoreCase))
                    return !string.IsNullOrEmpty(exePath) && SameRealPath(exePath, Path.Combine(root, "WordTeX.exe"));
                if (!string.Equals(processName, "python.exe", StringComparison.OrdinalIgnoreCase)
                    && !string.Equals(processName, "pythonw.exe", StringComparison.OrdinalIgnoreCase)) return false;
                string script = PythonScript(commandLine);
                if (script == null) return false;
                if (Path.IsPathRooted(script)) return SameRealPath(script, Path.Combine(root, "WordTeX.pyw"));
                // The working directory of another process is unknown; its own runtime still identifies it
                return string.Equals(Path.GetFileName(script), "WordTeX.pyw", StringComparison.OrdinalIgnoreCase)
                    && !string.IsNullOrEmpty(exePath) && IsReallyInside(exePath, root);
            }
            catch { return false; }
        }

        // ---- Access rights ---------------------------------------------------------------------

        // Replacing a directory as a whole, by its own rights or those of its parent
        private const FileSystemRights ReplaceChild =
            FileSystemRights.DeleteSubdirectoriesAndFiles | FileSystemRights.ChangePermissions | FileSystemRights.TakeOwnership;
        private const FileSystemRights ChangeContent =
            ReplaceChild | FileSystemRights.Delete | FileSystemRights.WriteData | FileSystemRights.AppendData;

        private static bool OthersMay(FileSystemRights rights, string dir, bool inherited)
        {
            var others = new[] { WellKnownSidType.WorldSid, WellKnownSidType.AuthenticatedUserSid,
                                 WellKnownSidType.BuiltinUsersSid, WellKnownSidType.InteractiveSid }
                .Select(t => new SecurityIdentifier(t, null)).ToList();
            // GENERIC_ALL and GENERIC_WRITE stay unmapped in entries that are only there to be inherited
            uint mask = (uint)rights | 0x50000000u;
            return Directory.GetAccessControl(dir, AccessControlSections.Access)
                .GetAccessRules(true, true, typeof(SecurityIdentifier)).Cast<FileSystemAccessRule>()
                .Any(r => r.AccessControlType == AccessControlType.Allow && others.Contains((SecurityIdentifier)r.IdentityReference)
                    && ((uint)r.FileSystemRights & mask) != 0
                    && (inherited ? r.InheritanceFlags != InheritanceFlags.None
                                  : (r.PropagationFlags & PropagationFlags.InheritOnly) == 0));
        }

        /// <summary>
        /// Whether all other accounts of this PC can change <paramref name="dir"/>, or swap it by renaming
        /// one of the directories above. A missing one is fine by itself: CreateInstallDir protects it.
        /// </summary>
        public static bool IsWritableByOthers(string dir)
        {
            try
            {
                dir = NormalizeDir(dir);
                for (string d = dir; !string.IsNullOrEmpty(d); d = Path.GetDirectoryName(d))
                {
                    if (!Directory.Exists(d)) continue;
                    bool isRoot = string.IsNullOrEmpty(Path.GetDirectoryName(d));
                    if (OthersMay(d == dir ? ChangeContent : isRoot ? ReplaceChild : ReplaceChild | FileSystemRights.Delete, d, false))
                        return true;
                }
            }
            catch { }
            return false;
        }

        /// <summary>
        /// Create a missing install directory. Below a drive root it would inherit write access for all
        /// users, who could then replace a program that starts with Windows. Existing directories keep
        /// their access rights.
        /// </summary>
        private static void CreateInstallDir(string root)
        {
            try
            {
                string parent = Path.GetDirectoryName(root);
                while (!string.IsNullOrEmpty(parent) && !Directory.Exists(parent)) parent = Path.GetDirectoryName(parent);
                if (!string.IsNullOrEmpty(parent) && OthersMay(ChangeContent, parent, true))
                {
                    const InheritanceFlags all = InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit;
                    var access = new DirectorySecurity();
                    access.SetAccessRuleProtection(true, false);
                    using (var user = WindowsIdentity.GetCurrent())
                        foreach (var sid in new[] { user.User, new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null),
                                                    new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null) })
                            access.AddAccessRule(new FileSystemAccessRule(sid, FileSystemRights.FullControl, all, PropagationFlags.None, AccessControlType.Allow));
                    access.AddAccessRule(new FileSystemAccessRule(new SecurityIdentifier(WellKnownSidType.BuiltinUsersSid, null),
                        FileSystemRights.ReadAndExecute, all, PropagationFlags.None, AccessControlType.Allow));
                    Directory.CreateDirectory(root, access);
                    return;
                }
            }
            catch { } // e.g. a network share without access rights; the callers warn when it stays writable
            Directory.CreateDirectory(root);
        }

        // ---- Install state -------------------------------------------------------------------

        public static PayloadManifest ReadInstalledManifest(string root)
        {
            try
            {
                string path = Path.Combine(root, ManifestName);
                if (!File.Exists(path)) return null;
                var m = new JavaScriptSerializer { MaxJsonLength = int.MaxValue }
                    .Deserialize<PayloadManifest>(File.ReadAllText(path, Encoding.UTF8));
                return (m != null && m.Files != null) ? m : null;
            }
            catch { return null; }
        }

        private static HashSet<string> ManifestPaths(PayloadManifest manifest)
        {
            var set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (manifest != null && manifest.Files != null)
                foreach (var f in manifest.Files)
                    if (f != null && !string.IsNullOrEmpty(f.Path)) set.Add(f.Path.Replace('\\', '/'));
            return set;
        }

        /// <summary>Directory recorded in data_location.json whether it exists or not; null when unset.</summary>
        private static string ReadDataPointer(string root)
        {
            string ptr = Path.Combine(root, PointerName);
            if (!File.Exists(ptr)) return null;
            var dict = new JavaScriptSerializer()
                .Deserialize<Dictionary<string, object>>(File.ReadAllText(ptr, Encoding.UTF8));
            if (dict == null || !dict.ContainsKey("data_dir")) throw new FormatException(ptr);
            string raw = Convert.ToString(dict["data_dir"]).Trim();
            if (raw.Length == 0) return null;
            return NormalizeDir(Path.IsPathRooted(raw) ? raw : Path.Combine(root, raw));
        }

        /// <summary>Directory recorded in data_location.json, or null when unset or missing on disk.</summary>
        public static string ResolveDataDir(string root)
        {
            try
            {
                string full = ReadDataPointer(root);
                return full != null && Directory.Exists(full) ? full : null;
            }
            catch { return null; }
        }

        /// <summary>
        /// The recorded configuration directory while it cannot be reached (OneDrive, USB drive), or the
        /// pointer file itself when it is unreadable; otherwise null. config\ is outdated in that case.
        /// </summary>
        public static string UnavailableDataDir(string root)
        {
            try
            {
                string full = ReadDataPointer(root);
                return full == null || Directory.Exists(full) || IsInside(full, root) ? null : full;
            }
            catch { return Path.Combine(root, PointerName); }
        }

        public static bool IsSourceRepository(string dir)
        {
            // Setup.cs is never shipped, so it identifies a source tree downloaded as ZIP (without .git)
            string git = Path.Combine(dir, ".git");
            return Directory.Exists(git) || File.Exists(git) || File.Exists(Path.Combine(dir, "installer", "Setup.cs"));
        }

        public static bool HasMarker(string dir)
        {
            return File.Exists(Path.Combine(dir, ManifestName))
                || File.Exists(Path.Combine(dir, "WordTeX.pyw"))
                || File.Exists(Path.Combine(dir, "WordTeX.exe"))
                || File.Exists(Path.Combine(dir, JournalName));
        }

        public static InstallTargetKind ClassifyTarget(string dir)
        {
            if (!Directory.Exists(dir))
                return File.Exists(dir) ? InstallTargetKind.Foreign : InstallTargetKind.Available;
            if (IsSourceRepository(dir)) return InstallTargetKind.SourceRepository;
            if (HasMarker(dir)) return InstallTargetKind.ExistingWordTeX;
            // An uninstall that kept the configuration leaves config\config.json (possibly next to
            // the user's own files); reinstalling there must keep working.
            try
            {
                string cfg = Path.Combine(dir, "config", "config.json");
                if (File.Exists(cfg) && File.ReadAllText(cfg, Encoding.UTF8).Contains("\"math_font\""))
                    return InstallTargetKind.Available;
            }
            catch { }
            bool onlyLeftovers = Directory.GetFileSystemEntries(dir).Select(Path.GetFileName).All(n =>
                IsProtected(n) || n == StageName || n == BackupName || n == "Uninstall.exe" || IsStateFile(n));
            return onlyLeftovers ? InstallTargetKind.Available : InstallTargetKind.Foreign;
        }

        /// <summary>
        /// Validate the requested directory. A non-empty directory without WordTeX in it is either
        /// replaced by its own "WordTeX" subfolder (wizard) or refused (silent mode).
        /// </summary>
        public static string ResolveInstallTarget(string requested, bool allowSubfolder)
        {
            string dir = NormalizeDir(requested);
            var kind = ClassifyTarget(dir);
            if (kind == InstallTargetKind.Foreign && allowSubfolder && !File.Exists(dir))
            {
                dir = Path.Combine(dir, "WordTeX");
                kind = ClassifyTarget(dir);
            }
            if (kind == InstallTargetKind.SourceRepository)
                throw new InvalidOperationException("目标是源代码目录，已拒绝安装以免覆盖源码：" + dir);
            if (kind == InstallTargetKind.Foreign)
                throw new InvalidOperationException("目标目录非空且不是 WordTeX 安装目录，已拒绝安装以免与其他文件混在一起：" + dir);
            return dir;
        }

        // ---- What belongs to WordTeX -----------------------------------------------------------

        private static bool IsRuntimeOurs(string root, HashSet<string> manifestPaths)
        {
            if (manifestPaths.Any(p => IsUnder(p, "runtime"))) return true;
            string rt = Path.Combine(root, "runtime");
            if (Directory.Exists(Path.Combine(rt, "Lib", "site-packages", "latex2mathml"))) return true;
            try
            {
                var dict = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(
                    File.ReadAllText(Path.Combine(root, "runtime.json"), Encoding.UTF8));
                return dict != null && dict.ContainsKey("python")
                    && IsInside(Convert.ToString(dict["python"]), rt);
            }
            catch { return false; }
        }

        /// <summary>Generated or unlisted program files: bytecode, venv contents, modules of pre-manifest versions.</summary>
        private static bool IsOwnedArtifact(string rel, bool hasManifest)
        {
            string low = rel.ToLowerInvariant();
            if (low.Contains("/__pycache__/")) return true;
            if (low.StartsWith("wordtex/"))
                // With a manifest every shipped module is listed, so any other file is the user's
                return !hasManifest && (low.EndsWith(".py") || low == "wordtex/assets/fonts/latinmodern-math.otf"
                    || low == "wordtex/assets/fonts/font-license.txt");
            if (!low.StartsWith("runtime/")) return false;
            string inner = low.Substring("runtime/".Length);
            if (inner.Contains("/"))
                return new[] { "lib/", "scripts/", "include/", "share/" }.Any(d => inner.StartsWith(d));
            return new[] { ".dll", ".exe", ".pyd", ".zip", "._pth", ".cat" }.Any(e => inner.EndsWith(e))
                || inner == "pyvenv.cfg" || inner == "license.txt" || inner == ".gitignore";
        }

        private static void WalkFiles(string dir, Action<string> onFile, Action<string> onLink)
        {
            foreach (string f in Directory.GetFiles(dir)) onFile(f);
            foreach (string d in Directory.GetDirectories(dir))
            {
                if (IsLink(d)) onLink(d);
                else WalkFiles(d, onFile, onLink);
            }
        }

        // ---- Deleting --------------------------------------------------------------------------

        private static bool TryDeleteFile(string path)
        {
            try
            {
                if (!File.Exists(path)) return true;
                var attr = File.GetAttributes(path);
                if ((attr & FileAttributes.ReadOnly) != 0) File.SetAttributes(path, attr & ~FileAttributes.ReadOnly);
                File.Delete(path);
                return true;
            }
            catch { return false; }
        }

        public static void TryRemoveEmptyDir(string path)
        {
            try
            {
                if (Directory.Exists(path) && !IsLink(path) && !Directory.EnumerateFileSystemEntries(path).Any())
                    Directory.Delete(path, false);
            }
            catch { }
        }

        /// <summary>Delete a directory tree. Links are unlinked, their targets stay untouched.</summary>
        public static bool DeleteTree(string path)
        {
            if (!Directory.Exists(path)) return true;
            try
            {
                if (IsLink(path))
                {
                    Directory.Delete(path, false);
                    return true;
                }
                bool ok = true;
                foreach (string f in Directory.GetFiles(path)) ok &= TryDeleteFile(f);
                foreach (string d in Directory.GetDirectories(path)) ok &= DeleteTree(d);
                if (ok) Directory.Delete(path, false);
                return ok;
            }
            catch { return false; }
        }

        public static void DeleteOwnConfigFiles(string dir)
        {
            if (!Directory.Exists(dir)) return;
            foreach (string pattern in OwnConfigPatterns)
                foreach (string f in Directory.GetFiles(dir, pattern)) TryDeleteFile(f);
            TryRemoveEmptyDir(dir);
        }

        /// <summary>
        /// Remove WordTeX from <paramref name="root"/> and nothing else. Returns the program files that
        /// could not be deleted. <paramref name="keepFile"/> (the running uninstaller) is left alone.
        /// </summary>
        public static List<string> RemoveProgramFiles(string root, bool purgeConfig, string keepFile, Action<string> log)
        {
            var failed = new List<string>();
            root = NormalizeDir(root);
            if (!Directory.Exists(root)) return failed;
            if (IsSourceRepository(root))
            {
                log("检测到源代码目录，已跳过文件删除以防误删开发代码。");
                return failed;
            }
            if (!HasMarker(root))
            {
                log("目录中没有 WordTeX 安装标记，已跳过文件删除：" + root);
                return failed;
            }
            if (File.Exists(Path.Combine(root, JournalName))) RollbackSwitch(root);

            string dataDir = ResolveDataDir(root);
            string offline = UnavailableDataDir(root);
            var manifest = ReadInstalledManifest(root);
            var listed = ManifestPaths(manifest);
            bool runtimeOurs = IsRuntimeOurs(root, listed);
            bool dataInside = dataDir != null && (IsInside(dataDir, root) || SamePath(dataDir, root));
            string manifestPath = Path.Combine(root, ManifestName);

            var targets = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string rel in listed.Concat(KnownFiles).Concat(manifest == null ? KnownGenericFiles : new string[0]))
            {
                if (IsProtected(rel)) continue;
                string full;
                try { full = ResolveUnder(root, rel); }
                catch { continue; }
                if (!HasLinkedParent(root, full)) targets.Add(full);
            }
            foreach (string top in OwnedDirs)
            {
                string dir = Path.Combine(root, top);
                if (!Directory.Exists(dir) || (top == "runtime" && !runtimeOurs)) continue;
                if (IsLink(dir))
                {
                    DeleteTree(dir);
                    continue;
                }
                try
                {
                    WalkFiles(dir, f =>
                    {
                        if (IsOwnedArtifact(RelativeTo(root, f), listed.Count > 0) && !IsUserData(f, root, dataDir)) targets.Add(f);
                    }, d => { });
                }
                catch (Exception ex) { log("扫描 " + top + " 目录时跳过部分内容：" + ex.Message); }
            }

            // The manifest marks the directory as ours, so it goes last: a failed uninstall can be repeated.
            targets.Remove(manifestPath);
            var pending = targets.Where(f => keepFile == null || !SamePath(f, keepFile)).ToList();
            for (int pass = 0; pass < 5 && pending.Count > 0; pass++)
            {
                // DLLs stay locked for a moment after their process was stopped
                if (pass > 0) Thread.Sleep(400);
                pending = pending.Where(f => !TryDeleteFile(f)).ToList();
            }
            DeleteTree(Path.Combine(root, StageName));
            DeleteTree(Path.Combine(root, BackupName));
            RemoveEmptyParents(root, targets);
            if (pending.Count > 0)
            {
                failed.AddRange(pending);
                var rest = new PayloadManifest
                {
                    Version = manifest == null ? "" : manifest.Version,
                    Files = failed.Select(f => new PayloadEntry { Path = RelativeTo(root, f) }).ToList()
                };
                WriteDurable(manifestPath, new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(rest));
                return failed;
            }
            TryDeleteFile(manifestPath);

            string localConfig = Path.Combine(root, "config");
            if (purgeConfig)
            {
                if (dataDir != null && !SamePath(dataDir, localConfig)) DeleteOwnConfigFiles(dataDir);
                if (IsLink(localConfig))
                {
                    log("config 是目录链接，只移除链接，未改动其指向的数据。");
                    DeleteTree(localConfig);
                }
                else DeleteOwnConfigFiles(localConfig);
            }
            if (offline != null)
                log((purgeConfig ? "配置目录当前不可用，其中的配置没有删除：" : "配置目录当前不可用，已保留它的位置记录：") + offline);
            if (purgeConfig || (!dataInside && offline == null)) TryDeleteFile(Path.Combine(root, PointerName));

            var left = Directory.GetFileSystemEntries(root).Where(e =>
                (keepFile == null || !SamePath(e, keepFile))
                && (purgeConfig || (!IsProtected(Path.GetFileName(e)) && !(dataInside && SamePath(e, dataDir))))).ToList();
            if (left.Count > 0) log("安装目录中还有 " + left.Count + " 项不属于 WordTeX 的内容，已保留，例如：" + left[0]);
            TryRemoveEmptyDir(root);
            return failed;
        }

        private static bool IsUserData(string file, string root, string dataDir)
        {
            // Someone may have moved the configuration below a program directory
            return dataDir != null && IsInside(dataDir, root) && IsInside(file, dataDir);
        }

        // ---- Configuration migration -------------------------------------------------------------

        public static bool HasExistingConfig(string root)
        {
            // A pointer counts even while its directory is offline (OneDrive, USB drive): replacing it with
            // an older configuration would disconnect the user's current one
            return File.Exists(Path.Combine(root, "config", "config.json")) || File.Exists(Path.Combine(root, PointerName));
        }

        /// <summary>
        /// Configuration directory in use by the install at <paramref name="root"/>, or null. It may be
        /// unavailable at the moment, or the pointer file if that is unreadable: an outdated config\ must
        /// not silently take its place.
        /// </summary>
        public static string FindConfigDir(string root)
        {
            string external = ResolveDataDir(root) ?? UnavailableDataDir(root);
            if (external != null) return external;
            string local = Path.Combine(root, "config");
            return File.Exists(Path.Combine(local, "config.json")) ? local : null;
        }

        /// <summary>
        /// Bring the configuration at <paramref name="migrateFrom"/> to a new install. A directory outside the
        /// previous install (e.g. OneDrive) stays where it is and is only referenced, even while it is
        /// unavailable; others are copied.
        /// </summary>
        public static void CarryOverConfig(string root, string migrateFrom, string previousInstall, bool keepPointer, Action<string> log)
        {
            string pointer = Path.Combine(root, PointerName);
            bool moved = !string.IsNullOrEmpty(previousInstall) && !SamePath(previousInstall, root);
            string external = moved ? FindConfigDir(previousInstall) : null;
            string oldPointer = moved ? Path.Combine(previousInstall, PointerName) : null;
            if (external != null && SamePath(external, oldPointer) && SamePath(external, migrateFrom))
            {
                File.Copy(oldPointer, pointer, true); // WordTeX explains the problem and saves nothing until it is solved
                log("无法读取原有的配置位置记录，已原样保留，请启动 WordTeX 后按提示重新选择配置目录：" + oldPointer);
                return;
            }
            if (external != null && SamePath(external, migrateFrom) && !IsInside(external, previousInstall))
            {
                WriteDurable(pointer, new JavaScriptSerializer().Serialize(new Dictionary<string, string> { { "data_dir", external } }));
                log((Directory.Exists(external) ? "继续使用原有的外部配置目录："
                    : "原有的外部配置目录当前不可用，已保留它的位置，恢复后重启 WordTeX 即可使用：") + external);
                return;
            }
            if (!Directory.Exists(migrateFrom) && !File.Exists(migrateFrom))
                throw new DirectoryNotFoundException("旧配置目录不存在：" + migrateFrom);
            string configDir = Path.Combine(root, "config");
            int count = MigrateConfig(migrateFrom, configDir);
            if (!keepPointer && File.Exists(pointer)) File.Delete(pointer);
            if (count > 0) log("已从 " + migrateFrom + " 迁移 " + count + " 个配置文件至 " + configDir);
        }

        /// <summary>Copy *.json from an older configuration directory, backing up files it replaces.</summary>
        public static int MigrateConfig(string source, string configDir)
        {
            string src = Path.GetFullPath(source.Trim());
            if (File.Exists(src)) src = Path.GetDirectoryName(src);
            if (!Directory.Exists(src) || SamePath(src, configDir)) return 0;
            Directory.CreateDirectory(configDir);
            int count = 0;
            // config.json goes last: while it is missing, a repeated install still detects the old configuration
            foreach (string file in Directory.GetFiles(src, "*.json")
                .OrderBy(f => string.Equals(Path.GetFileName(f), "config.json", StringComparison.OrdinalIgnoreCase)))
            {
                string name = Path.GetFileName(file);
                if (IsProtected(name) || string.Equals(name, ManifestName, StringComparison.OrdinalIgnoreCase)
                    || string.Equals(name, "runtime.json", StringComparison.OrdinalIgnoreCase)) continue;
                string dst = Path.Combine(configDir, name);
                if (File.Exists(dst))
                {
                    if (File.ReadAllBytes(dst).SequenceEqual(File.ReadAllBytes(file))) continue;
                    string bak = dst + ".bak";
                    for (int i = 1; File.Exists(bak); i++) bak = dst + ".bak." + i;
                    File.Copy(dst, bak);
                }
                File.Copy(file, dst, true);
                count++;
            }
            return count;
        }

        /// <summary>Copy the configuration in use to a directory that the uninstall leaves alone, or throw.</summary>
        public static void BackupConfig(string root, string backupTo, Action<string> log)
        {
            string offline = UnavailableDataDir(root);
            if (offline != null)
                throw new InvalidOperationException("配置目录当前不可用，无法备份。请恢复该目录后重试，或不备份直接卸载：" + offline);
            string local = Path.Combine(root, "config");
            string source = ResolveDataDir(root) ?? local;
            string dest = NormalizeDir(backupTo);
            if (SameRealPath(dest, source) || SameRealPath(dest, local) || SameRealPath(dest, root) || IsReallyInside(dest, root))
                throw new InvalidOperationException("备份目录不能是当前配置目录，也不能在安装目录内，请另选一个目录：" + dest);
            if (!Directory.Exists(source) || Directory.GetFiles(source, "*.json").Length == 0)
            {
                log("没有找到可备份的配置文件：" + source);
                return;
            }
            MigrateConfig(source, dest);
            log("已将配置数据备份至：" + dest);
        }

        private static void RemoveEmptyParents(string root, IEnumerable<string> files)
        {
            var dirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string f in files)
            {
                string dir = Path.GetDirectoryName(f);
                while (!string.IsNullOrEmpty(dir) && IsInside(dir, root) && dirs.Add(dir))
                    dir = Path.GetDirectoryName(dir);
            }
            foreach (string top in OwnedDirs)
            {
                string dir = Path.Combine(root, top);
                // venv creation leaves empty folders (Include\) that hold no file to derive them from
                if (dirs.Contains(dir) && Directory.Exists(dir)) CollectDirs(dir, dirs);
            }
            foreach (string dir in dirs.OrderByDescending(d => d.Length)) TryRemoveEmptyDir(dir);
        }

        private static void CollectDirs(string dir, HashSet<string> into)
        {
            foreach (string d in Directory.GetDirectories(dir))
            {
                if (IsLink(d)) continue;
                into.Add(d);
                CollectDirs(d, into);
            }
        }

        // ---- Staged switch ----------------------------------------------------------------------

        /// <summary>
        /// Undo a switch that never finished, then drop leftovers of earlier runs. Returns whether there is
        /// a runtime directory now, including one just restored; a failed install must not remove it.
        /// </summary>
        public static bool PrepareStage(string root)
        {
            if (!Directory.Exists(root)) CreateInstallDir(root);
            if (File.Exists(Path.Combine(root, JournalName))) RollbackSwitch(root);
            string stage = Path.Combine(root, StageName);
            if (!DeleteTree(stage) || !DeleteTree(Path.Combine(root, BackupName)))
                throw new IOException("无法清理上次安装留下的临时目录，请关闭占用它的程序后重试：" + root);
            Directory.CreateDirectory(stage);
            return Directory.Exists(Path.Combine(root, "runtime"));
        }

        /// <summary>
        /// Anything missing from the stage would be taken for a file the new version no longer ships, and
        /// the installed one would be removed.
        /// </summary>
        private static void RequireCompleteStage(string stage)
        {
            var manifest = ReadInstalledManifest(stage);
            string missing = manifest == null || manifest.Files.Count == 0
                ? ManifestName
                : ManifestPaths(manifest).Concat(new[] { "runtime.json" }).FirstOrDefault(rel => !File.Exists(ResolveUnder(stage, rel)));
            if (missing != null)
                throw new InvalidOperationException("待安装的文件不完整（缺少 " + missing + "），原有版本未改动，请重新运行安装程序。");
        }

        /// <summary>
        /// Replace the program files in <paramref name="root"/> with the verified files in the stage
        /// directory. On any failure the previous version is restored and the error is rethrown.
        /// </summary>
        public static void SwitchToStage(string root, Action<string> log)
        {
            string stage = Path.Combine(root, StageName);
            string backup = Path.Combine(root, BackupName);
            string journal = Path.Combine(root, JournalName);
            var previous = ManifestPaths(ReadInstalledManifest(root));

            RequireCompleteStage(stage);
            foreach (string top in OwnedDirs)
            {
                if (Directory.Exists(Path.Combine(stage, top))) KeepUserFiles(root, stage, top, previous, log);
            }
            var units = PlanSwitch(root, stage, previous);
            Directory.CreateDirectory(backup);
            // Rename into place, so that a journal that exists is always complete
            string journalTmp = Path.Combine(backup, JournalName);
            WriteDurable(journalTmp, new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(units));
            File.Move(journalTmp, journal);
            try
            {
                foreach (var u in units)
                {
                    string target = ResolveUnder(root, u.Rel);
                    if (u.HadOld) Move(target, ResolveUnder(backup, u.Rel), u.IsDir);
                    if (u.HasNew) Move(ResolveUnder(stage, u.Rel), target, u.IsDir);
                }
            }
            catch (Exception ex)
            {
                try
                {
                    RollbackSwitch(root);
                }
                catch (Exception rollbackError)
                {
                    throw new InvalidOperationException(
                        "替换程序文件失败，且未能完全恢复旧版本，请关闭 WordTeX 与占用安装目录的程序后重新运行安装程序。\n"
                        + ex.Message + "\n" + rollbackError.Message, ex);
                }
                throw new InvalidOperationException(
                    "替换程序文件失败，已恢复原有版本。请关闭正在使用安装目录的程序后重试。\n" + ex.Message, ex);
            }

            // Removing the journal is the commit point; leftovers are swept by the next run at worst.
            File.Delete(journal);
            DeleteTree(backup);
            DeleteTree(stage);
            int stale = units.Count(u => !u.HasNew);
            if (stale > 0) log("已清理旧版本残留文件 " + stale + " 项。");
        }

        private static List<SwitchUnit> PlanSwitch(string root, string stage, HashSet<string> previous)
        {
            var units = new List<SwitchUnit>();
            bool upgrading = HasMarker(root);
            var staged = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string top in OwnedDirs)
            {
                if (!Directory.Exists(Path.Combine(stage, top))) continue;
                units.Add(new SwitchUnit { Rel = top, IsDir = true, HasNew = true, HadOld = Directory.Exists(Path.Combine(root, top)) });
            }
            WalkFiles(stage, f =>
            {
                string rel = RelativeTo(stage, f);
                if (OwnedDirs.Any(d => IsUnder(rel, d))) return;
                if (IsProtected(rel)) throw new InvalidOperationException("安装包不应包含用户配置：" + rel);
                string target = ResolveUnder(root, rel);
                if (HasLinkedParent(root, target))
                    throw new InvalidOperationException("安装目录中的子目录是指向别处的链接，已停止安装：" + target);
                if (!upgrading && File.Exists(target) && !KnownFiles.Contains(rel, StringComparer.OrdinalIgnoreCase))
                    throw new InvalidOperationException("目标目录中已有同名文件，为避免覆盖已停止安装：" + target);
                staged.Add(rel);
                units.Add(new SwitchUnit { Rel = rel, HasNew = true, HadOld = File.Exists(target) });
            }, d => { });

            foreach (string rel in previous.Concat(KnownFiles).Distinct(StringComparer.OrdinalIgnoreCase))
            {
                if (staged.Contains(rel) || IsProtected(rel)) continue;
                // A package without its own runtime keeps the installed one; the setup file may be running
                if (IsUnder(rel, "runtime") || IsUnder(rel, "wordtex")
                    || string.Equals(rel, "WordTeX.Setup.exe", StringComparison.OrdinalIgnoreCase)) continue;
                string target;
                try { target = ResolveUnder(root, rel); }
                catch { continue; }
                if (File.Exists(target) && !HasLinkedParent(root, target))
                    units.Add(new SwitchUnit { Rel = rel, HadOld = true });
            }
            return units;
        }

        /// <summary>Copy files the user put inside a program directory, so replacing it keeps them.</summary>
        private static void KeepUserFiles(string root, string stage, string top, HashSet<string> previous, Action<string> log)
        {
            string dir = Path.Combine(root, top);
            if (!Directory.Exists(dir) || IsLink(dir)) return;
            bool ours = top == "runtime" ? IsRuntimeOurs(root, previous) : HasMarker(root);
            string dataDir = ResolveDataDir(root);
            int kept = 0;
            WalkFiles(dir, f =>
            {
                string rel = RelativeTo(root, f);
                if (previous.Contains(rel) || (ours && IsOwnedArtifact(rel, previous.Count > 0) && !IsUserData(f, root, dataDir))) return;
                string dst = ResolveUnder(stage, rel);
                if (File.Exists(dst)) return;
                Directory.CreateDirectory(Path.GetDirectoryName(dst));
                File.Copy(f, dst);
                kept++;
            }, d => log("程序目录中的链接不会带入新版本（其指向的数据不受影响）：" + d));
            if (kept > 0) log("已保留 " + top + " 目录中的 " + kept + " 个用户文件。");
        }

        public static void RollbackSwitch(string root)
        {
            string journal = Path.Combine(root, JournalName);
            string backup = Path.Combine(root, BackupName);
            var units = new JavaScriptSerializer { MaxJsonLength = int.MaxValue }
                .Deserialize<List<SwitchUnit>>(File.ReadAllText(journal, Encoding.UTF8)) ?? new List<SwitchUnit>();
            units.Reverse();
            foreach (var u in units)
            {
                string target = ResolveUnder(root, u.Rel);
                string old = ResolveUnder(backup, u.Rel);
                bool oldMoved = u.IsDir ? Directory.Exists(old) : File.Exists(old);
                if (u.HadOld && !oldMoved) continue; // this unit was never touched
                string staged = ResolveUnder(Path.Combine(root, StageName), u.Rel);
                bool stillStaged = u.IsDir ? Directory.Exists(staged) : File.Exists(staged);
                bool present = u.IsDir ? Directory.Exists(target) : File.Exists(target);
                if (u.HasNew && present && !stillStaged) Move(target, staged, u.IsDir);
                if (oldMoved) Move(old, target, u.IsDir);
            }
            File.Delete(journal);
            DeleteTree(backup);
            DeleteTree(Path.Combine(root, StageName));
        }

        private static void Move(string from, string to, bool isDir)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(to));
            for (int attempt = 1; ; attempt++)
            {
                try
                {
                    if (isDir) Directory.Move(from, to);
                    else File.Move(from, to);
                    return;
                }
                catch (Exception ex)
                {
                    if (!(ex is IOException || ex is UnauthorizedAccessException)) throw;
                    if (attempt >= MoveAttempts) throw new IOException("文件被占用或无权限：" + from + "（" + ex.Message.Trim() + "）", ex);
                    Thread.Sleep(MoveDelayMs);
                }
            }
        }

        private static void WriteDurable(string path, string text)
        {
            using (var fs = new FileStream(path, FileMode.Create, FileAccess.Write))
            {
                byte[] data = new UTF8Encoding(false).GetBytes(text);
                fs.Write(data, 0, data.Length);
                fs.Flush(true);
            }
        }

        // ---- %LOCALAPPDATA%\WordTeX ---------------------------------------------------------------

        /// <summary>Files of the installer and of wordtex/update_state.py, with those of interrupted writes.</summary>
        private static bool IsStateFile(string name)
        {
            return new[] { "setup.log", "last_upgrade.json", "last_upgrade.json.tmp", "update_state.json" }
                    .Contains(name, StringComparer.OrdinalIgnoreCase)
                || (name.StartsWith(".update_state.json.", StringComparison.OrdinalIgnoreCase)
                    && name.EndsWith(".tmp", StringComparison.OrdinalIgnoreCase));
        }

        public static void DeleteStateFiles(string stateDir)
        {
            if (!Directory.Exists(stateDir)) return;
            foreach (string f in Directory.GetFiles(stateDir))
                if (IsStateFile(Path.GetFileName(f))) TryDeleteFile(f);
            TryRemoveEmptyDir(stateDir);
        }

        public static void WriteUpgradeResult(string stateDir, bool ok, string version, string message, string logPath)
        {
            Directory.CreateDirectory(stateDir);
            // The application ignores the file unless all three texts are strings
            var data = new Dictionary<string, object>
            {
                { "ok", ok }, { "version", version ?? "" }, { "message", message ?? "" }, { "log_path", logPath ?? "" }
            };
            string path = Path.Combine(stateDir, "last_upgrade.json");
            string tmp = path + ".tmp";
            WriteDurable(tmp, new JavaScriptSerializer().Serialize(data));
            if (File.Exists(path)) File.Delete(path);
            File.Move(tmp, path);
        }
    }
}
