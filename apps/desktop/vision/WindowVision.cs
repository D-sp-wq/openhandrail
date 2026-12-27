// Window snapshots are one-shot. The shared monitor has its own consent UI.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage.Streams;

class WindowVision {
    [StructLayout(LayoutKind.Sequential)]
    struct Rect { public int left, top, right, bottom; }
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr hwnd, out Rect rect);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr hwnd, IntPtr dc, uint flags);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);

    static void CheckTarget(IntPtr hwnd, uint expected) {
        uint pid;
        if (hwnd == IntPtr.Zero || GetForegroundWindow() != hwnd || IsIconic(hwnd) ||
            GetWindowThreadProcessId(hwnd, out pid) == 0 || pid != expected)
            throw new InvalidOperationException();
    }

    static Bitmap Capture(IntPtr hwnd, uint pid) {
        CheckTarget(hwnd, pid);
        Rect rc;
        if (!GetClientRect(hwnd, out rc) || rc.right < 10 || rc.bottom < 10 ||
            rc.right > 8192 || rc.bottom > 8192 || (long)rc.right * rc.bottom > 18000000)
            throw new InvalidOperationException();
        var bitmap = new Bitmap(rc.right, rc.bottom, PixelFormat.Format24bppRgb);
        using (var graphics = Graphics.FromImage(bitmap)) {
            graphics.Clear(Color.Black);
            IntPtr dc = graphics.GetHdc();
            try {
                // Client only, including composited content. Never fall back to desktop pixels.
                if (!PrintWindow(hwnd, dc, 3)) throw new InvalidOperationException();
            } finally { graphics.ReleaseHdc(dc); }
        }
        CheckTarget(hwnd, pid);
        Rect after;
        if (!GetClientRect(hwnd, out after) || after.right != rc.right || after.bottom != rc.bottom)
            throw new InvalidOperationException();
        return bitmap;
    }

    static T Read<T>(Windows.Foundation.IAsyncOperation<T> operation) {
        while (operation.Status == Windows.Foundation.AsyncStatus.Started)
            System.Threading.Thread.Sleep(5);
        return operation.GetResults();
    }

    static string ReadText(Bitmap image) {
        var engine = OcrEngine.TryCreateFromUserProfileLanguages();
        if (engine == null && OcrEngine.AvailableRecognizerLanguages.Count > 0)
            engine = OcrEngine.TryCreateFromLanguage(OcrEngine.AvailableRecognizerLanguages[0]);
        if (engine == null) throw new InvalidOperationException();
        using (var png = new MemoryStream())
        using (var stream = new InMemoryRandomAccessStream()) {
            image.Save(png, ImageFormat.Png);
            using (var writer = new DataWriter(stream)) {
                writer.WriteBytes(png.ToArray());
                Read<uint>(writer.StoreAsync());
                writer.DetachStream();
            }
            stream.Seek(0);
            var decoder = Read(BitmapDecoder.CreateAsync(stream));
            using (var pixels = Read(decoder.GetSoftwareBitmapAsync(BitmapPixelFormat.Bgra8,
                       BitmapAlphaMode.Ignore))) {
                var result = Read(engine.RecognizeAsync(pixels));
                var lines = new List<string>();
                foreach (var line in result.Lines) lines.Add(line.Text);
                var text = String.Join("\n", lines);
                return text.Length > 4000 ? text.Substring(0, 4000) : text;
            }
        }
    }

    public static Bitmap Scale(Bitmap source, int max) {
        double factor = Math.Min(1.0, (double)max / Math.Max(source.Width, source.Height));
        return new Bitmap(source, Math.Max(1, (int)(source.Width * factor)), Math.Max(1, (int)(source.Height * factor)));
    }

    static string Preview(Bitmap source) {
        using (var bytes = new MemoryStream())
        using (var image = Scale(source, 1280)) {
            image.Save(bytes, ImageFormat.Jpeg);
            if (bytes.Length > 1200000) throw new InvalidOperationException();
            return Convert.ToBase64String(bytes.ToArray());
        }
    }

    static int Main(string[] args) {
        try {
            SetProcessDpiAwarenessContext(new IntPtr(-4));
            if (args[0] == "desktop") return DesktopStream.Run(args);
            var hwnd = new IntPtr(long.Parse(args[0]));
            uint pid = uint.Parse(args[1]);
            using (var bitmap = Capture(hwnd, pid)) {
                using (var g = Graphics.FromImage(bitmap)) {
                    for (int i = 4; i < args.Length; i += 4)
                        g.FillRectangle(Brushes.Black, int.Parse(args[i]), int.Parse(args[i+1]),
                                         int.Parse(args[i+2]), int.Parse(args[i+3]));
                }
                string text = "", status = "disabled";
                if (args[2] == "ocr") {
                    try {
                        using (var image = Scale(bitmap, Math.Min(3200, (int)OcrEngine.MaxImageDimension)))
                            text = ReadText(image);
                        status = text.Length == 0 ? "empty" : "ok";
                    } catch { status = "unavailable"; }
                }
                var jpeg = args[3] == "preview" ? Preview(bitmap) : null;
                CheckTarget(hwnd, pid);
                var result = new { width = bitmap.Width, height = bitmap.Height, jpeg, text, status };
                var output = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(result));
                Console.OpenStandardOutput().Write(output, 0, output.Length);
            }
            return 0;
        } catch { return 2; }
    }
}
