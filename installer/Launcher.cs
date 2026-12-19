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
                    "未检测到可用的 Python 3.10+ 运行环境（pythonw.exe）。\n请安装 Python 3.10+ 或重新运行 WordTeX 安装程序绑定环境。",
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
                psi.EnvironmentVariables["WORDTEX_APP_ROOT"] = appDir;
                Process.Start(psi);
                return 0;
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "启动 WordTeX 失败：\n" + ex.Message,
                    "WordTeX 启动错误",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
                return 3;
            }
        }

        private static string ResolvePythonw(string appDir)
        {
            // 0. Prefer embedded standalone runtime (`<InstallDir>\runtime\pythonw.exe`) first for zero-dependency portability
            string bundledPyw = Path.Combine(appDir, "runtime", "pythonw.exe");
            if (File.Exists(bundledPyw))
                return bundledPyw;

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
                        if (!string.IsNullOrEmpty(cand) && File.Exists(cand))
                            return cand;
                    }
                }
                catch { }
            }

            // 2. Search PATH and common Python / Conda directories
            var candidates = new List<string>();
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string seg in pathEnv.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                try
                {
                    string p = Path.Combine(seg.Trim(), "pythonw.exe");
                    if (File.Exists(p)) candidates.Add(p);
                }
                catch { }
            }

            string localPrograms = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Python");
            if (Directory.Exists(localPrograms))
            {
                try
                {
                    foreach (string sub in Directory.GetDirectories(localPrograms, "Python3*"))
                    {
                        string p = Path.Combine(sub, "pythonw.exe");
                        if (File.Exists(p)) candidates.Add(p);
                    }
                }
                catch { }
            }

            foreach (string drive in new[] { "C:\\", "D:\\", "E:\\" })
            {
                foreach (string rel in new[] { "Anaconda3", "Miniconda3", "001Softwares\\A02IDEs\\Anaconda", "ProgramData\\anaconda3", "ProgramData\\miniconda3" })
                {
                    string p = Path.Combine(drive, rel, "pythonw.exe");
                    if (File.Exists(p)) candidates.Add(p);
                }
            }

            foreach (string cand in candidates)
            {
                if (File.Exists(cand)) return cand;
            }
            return null;
        }
    }
}
