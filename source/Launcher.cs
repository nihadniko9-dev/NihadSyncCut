using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;
using System.Reflection;
[assembly: AssemblyTitle("Nihad SyncCut")]
[assembly: AssemblyProduct("Nihad SyncCut")]
[assembly: AssemblyCompany("Nihad Jiad Yousef")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class Launcher {
    static string Quote(string arg) { return "\"" + arg.Replace("\"", "\\\"") + "\""; }
    static ProcessStartInfo ProcessInfo(string exe, string args, string root) {
        var info=new ProcessStartInfo(exe,args); info.WorkingDirectory=root; info.UseShellExecute=false; info.CreateNoWindow=true;
        info.EnvironmentVariables["PYTHONUTF8"]="1"; info.EnvironmentVariables["PYTHONNOUSERSITE"]="1"; info.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"]="1";
        info.EnvironmentVariables["OPENBLAS_NUM_THREADS"]="1"; info.EnvironmentVariables["OMP_NUM_THREADS"]="1";
        return info;
    }
    static IEnumerable<string> Runtimes(string root) {
        string pf=Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        string local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        yield return Environment.GetEnvironmentVariable("SYNCUT_PYTHON");
        yield return Path.Combine(root,"runtime","Scripts","python.exe");
        yield return Path.Combine(root,"runtime","python.exe");
        yield return Path.Combine(pf,@"BSKL\AI MACHINE\Render Engine\python.exe");
        string user=Path.Combine(local,@"Programs\Python");
        if(Directory.Exists(user)) foreach(var path in Directory.GetDirectories(user,"Python*")) yield return Path.Combine(path,"python.exe");
        string blender=Path.Combine(pf,"Blender Foundation");
        if(Directory.Exists(blender)) foreach(var ver in Directory.GetDirectories(blender,"Blender*")) foreach(var rel in Directory.GetDirectories(ver)) yield return Path.Combine(rel,@"python\bin\python.exe");
        foreach(var dir in (Environment.GetEnvironmentVariable("PATH")??"").Split(';')) {
            string path=dir.Trim().Trim('"'); if(path.Length>0&&!path.EndsWith("WindowsApps",StringComparison.OrdinalIgnoreCase)) yield return Path.Combine(path,"python.exe");
        }
    }
    [STAThread] static void Main(string[] args) {
        string root=AppDomain.CurrentDomain.BaseDirectory; string app=Path.Combine(root,"app","app.py");
        try {
            if(!File.Exists(app)) throw new Exception("Extract the entire NihadSyncCut folder before starting the app.");
            foreach(string exe in Runtimes(root)) {
                if(String.IsNullOrEmpty(exe)||!File.Exists(exe))continue;
                try {
                    var probe=ProcessInfo(exe,"-c "+Quote("import sys,struct,numpy;assert sys.version_info>=(3,9) and struct.calcsize('P')==8"),root);
                    using(var test=Process.Start(probe)) { if(!test.WaitForExit(15000)){test.Kill();continue;} if(test.ExitCode!=0)continue; }
                    string arguments=Quote(app);
                    if(args.Length==1 || (args.Length==2 && args[0]=="--background")) {
                        string setup=Path.GetFullPath(args[args.Length-1]);
                        if(!File.Exists(setup) || !String.Equals(Path.GetExtension(setup),".json",StringComparison.OrdinalIgnoreCase)) throw new Exception("Select an existing SyncCut Setup.json file.");
                        arguments+=" --background "+Quote(setup);
                    }
                    var process=Process.Start(ProcessInfo(exe,arguments,root));
                    try { process.PriorityClass=ProcessPriorityClass.BelowNormal; } catch(InvalidOperationException) { } catch(System.ComponentModel.Win32Exception) { }
                    return;
                } catch(System.ComponentModel.Win32Exception) { continue; }
            }
            throw new Exception("A 64-bit Python runtime with NumPy is required. Open Guide.html for setup, or set SYNCUT_PYTHON to your Python executable.");
        } catch(Exception ex) { MessageBox.Show(ex.Message,"Nihad SyncCut",MessageBoxButtons.OK,MessageBoxIcon.Information); }
    }
}
