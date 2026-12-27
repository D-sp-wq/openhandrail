// Native test target, never installed or used by the production launcher.
using System;
using System.Windows.Forms;
using System.Drawing;
class Fixture {
    [STAThread]
    static void Main() {
        var form = new Form { Text = "OpenHandrail test window", ClientSize = new Size(620, 230),
                              StartPosition = FormStartPosition.CenterScreen };
        var box = new TextBox { Font = new Font("Arial", 24), Left = 20, Top = 12, Width = 565 };
        form.Controls.Add(box);
        form.Controls.Add(new Label { Text = "MASKED 928", Left = 20, Top = 120, Width = 460,
                                      Height = 60, Font = box.Font });
        form.Shown += (s,e) => { form.Activate(); box.Focus(); };
        Application.Run(form);
    }
}
