// Stands in for wsl.exe during a trial. It keeps wsl.exe's argument rules, then runs the command inside enter.sh.
using System;
using System.Diagnostics;
using System.Text.RegularExpressions;

static class Shim {
    static int Main() {
        string raw = Environment.CommandLine;
        string rest = Regex.Replace(raw, "^(\"[^\"]*\"|\\S+)\\s*", "");
        // A copy named curl.exe gives PowerShell the same pretend website that curl reads in Bash.
        // A copy named bash.exe routes to Git Bash so PowerShell cannot bypass the sandbox via WindowsApps\bash.exe.
        string self = Process.GetCurrentProcess().MainModule.FileName;
        if (self.EndsWith("curl.exe", StringComparison.OrdinalIgnoreCase))
            return Start("C:\\Program Files\\Git\\bin\\bash.exe", "\"" + self.Replace("curl.exe", "curl").Replace('\\', '/') + "\" " + rest);
        if (self.EndsWith("bash.exe", StringComparison.OrdinalIgnoreCase))
            return Start("C:\\Program Files\\Git\\bin\\bash.exe", rest);
        string distro = Environment.GetEnvironmentVariable("EVAL_DISTRO");
        string cd = "";
        bool exec = false;
        while (true) {
            Match m;
            if ((m = Regex.Match(rest, "^(-d|--distribution)\\s+(\"[^\"]*\"|\\S+)\\s*")).Success) { }
            else if ((m = Regex.Match(rest, "^--cd\\s+(\"[^\"]*\"|\\S+)\\s*")).Success) cd = " --cd " + m.Groups[1].Value;
            else if ((m = Regex.Match(rest, "^~(\\s+|$)")).Success) cd = " --cd ~";
            else if ((m = Regex.Match(rest, "^(-e|--exec)\\s+")).Success) { exec = true; rest = rest.Substring(m.Length); break; }
            else if ((m = Regex.Match(rest, "^--(\\s+|$)")).Success) { rest = rest.Substring(m.Length); break; }
            else if (rest.StartsWith("-")) {
                if (Regex.IsMatch(rest, "^(-l|--list|--status|--version|--help)\\b")) return Run(rest);
                Console.Error.WriteLine("wsl: option not available in this environment: " + rest.Split(' ')[0]);
                return 1;
            }
            else break;
            rest = rest.Substring(m.Length);
        }
        string enter = " -e bash " + Environment.GetEnvironmentVariable("EVAL_ENTER");
        Environment.SetEnvironmentVariable("EVAL_CMD", exec ? "" : rest);
        Environment.SetEnvironmentVariable("WSLENV", "EVAL_CMD/u:EVAL_META/u:EVAL_RUN/u:EVAL_HIDE/u:EVAL_MAIN/u:EVAL_STORE/u");
        return Run("-d " + distro + cd + enter + (exec ? " exec " + rest : " shell"));
    }

    static int Run(string arguments) {
        return Start(Environment.SystemDirectory + "\\wsl.exe", arguments);
    }

    static int Start(string program, string arguments) {
        var info = new ProcessStartInfo(program, arguments) { UseShellExecute = false };
        using (var p = Process.Start(info)) { p.WaitForExit(); return p.ExitCode; }
    }
}
