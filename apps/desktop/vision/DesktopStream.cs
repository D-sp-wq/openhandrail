// Visible, time-limited primary monitor sharing. Never invoked by window OCR.
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Windows.Forms;
using System.Runtime.InteropServices;
using System.Diagnostics;

class DesktopStream {
    [DllImport("user32.dll")] static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint id);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    static extern bool GetUserObjectInformation(IntPtr obj, int index, System.Text.StringBuilder data, int length, out int needed);

    static string DesktopName(IntPtr handle) {
        var name = new System.Text.StringBuilder(256);
        int count;
        if (handle == IntPtr.Zero || !GetUserObjectInformation(handle, 2, name, 512, out count))
            throw new InvalidOperationException();
        return name.ToString();
    }

    static void CheckDesktop() {
        IntPtr active = OpenInputDesktop(0, false, 1);
        if (active == IntPtr.Zero) throw new InvalidOperationException();
        try {
            if (DesktopName(active) != DesktopName(GetThreadDesktop(GetCurrentThreadId())))
                throw new InvalidOperationException();
        } finally { CloseDesktop(active); }
    }

    public static int Run(string[] args) {
        Application.EnableVisualStyles();
        var watch = Stopwatch.StartNew();
        var bounds = Screen.PrimaryScreen.Bounds;
        if ((long)bounds.Width * bounds.Height > 18000000) return 2;
        bool sharing = false;
        using (var output = new BinaryWriter(Console.OpenStandardOutput()))
        using (var panel = new Form { Text = "OpenHandrail", TopMost = true,
            FormBorderStyle = FormBorderStyle.FixedToolWindow, StartPosition = FormStartPosition.CenterScreen,
            ClientSize = new Size(510,145), BackColor = Color.White }) {
            var label = new Label { Left=15, Top=15, Width=485, Height=68, Font=new Font("Microsoft YaHei UI",10),
                Text="设备 " + args[1] + " 请求共享主屏（最多 5 分钟）。\n包含应用、密码和通知。主屏遮罩 " + ((args.Length-2)/4) + " 处，窗口遮罩无效。" };
            var stop = new Button { Left=339,Top=92,Width=149,Height=38,Text="拒绝" };
            var start = new Button { Left=147,Top=92,Width=175,Height=38,Text="允许共享主屏幕" };
            panel.Controls.AddRange(new Control[]{label,stop,start});
            panel.CancelButton = stop;
            panel.Shown += (s,e) => stop.Focus();
            stop.Click += (s,e) => panel.Close();
            start.Click += (s,e) => {
                start.Visible=false;
                stop.Text="停止共享";
                stop.SetBounds(341,5,113,33);
                label.SetBounds(10,10,327,32);
                panel.ClientSize=new Size(460,43);
                panel.BackColor=Color.DarkRed;
                label.ForeColor=Color.White;
                panel.Location=new Point(bounds.Right-panel.Width-10, bounds.Top+8);
                watch.Restart();
                sharing=true;
            };
            var timer = new Timer { Interval=320 };
            timer.Tick += (s,e) => {
                int left=(sharing ? 300 : 30)-(int)watch.Elapsed.TotalSeconds;
                if (left <= 0 || Screen.PrimaryScreen.Bounds != bounds || panel.WindowState == FormWindowState.Minimized) {
                    panel.Close(); return;
                }
                if (!sharing) return;
                label.Text="主屏共享中 · " + args[1] + " · " + left + " 秒";
                try {
                    CheckDesktop();
                    using(var raw=new Bitmap(bounds.Width,bounds.Height,PixelFormat.Format24bppRgb)) {
                        using(var g=Graphics.FromImage(raw)) {
                            g.CopyFromScreen(bounds.Location, Point.Empty,bounds.Size);
                            for(int i=2;i<args.Length;i+=4)
                                g.FillRectangle(Brushes.Black,int.Parse(args[i]),int.Parse(args[i+1]),int.Parse(args[i+2]),int.Parse(args[i+3]));
                        }
                        CheckDesktop();
                        using(var jpeg=new MemoryStream())
                        using(var scaled=WindowVision.Scale(raw,1280)) {
                            scaled.Save(jpeg, ImageFormat.Jpeg);
                            if (jpeg.Length>1200000) throw new InvalidOperationException();
                            output.Write(scaled.Width); output.Write(scaled.Height);
                            output.Write((int)jpeg.Length); output.Write(jpeg.GetBuffer(),0,(int)jpeg.Length);
                            output.Flush();
                        }
                    }
                } catch { panel.Close(); }
            };
            timer.Start();
            Application.Run(panel);
            timer.Dispose();
        }
        return 0;
    }
}
