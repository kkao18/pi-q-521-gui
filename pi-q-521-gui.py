"""
Interactive control window for a PI Q-521 stage on an E-873.1A controller
connected to pc via usb.
Opens right after the interface-selection dialog and stays open for live
jogging/stepping/limit moves/parameter changes.

Requires: pipython, tkinter (tkinter ships with standard Python on Windows/Mac;
on Linux you may need `sudo apt install python3-tk`)
Edit: requires PI's GCS driver to connect to the controller (installed as part
of PI's Software Suite).

"""

import tkinter as tk
from tkinter import ttk, messagebox

from pipython import GCSDevice, pitools

CONTROLLER_NAME = 'E-873.1A'
STAGES = ['Q-521.130'] 
REFMODES = ['FRF']
AXIS = '1' # q-521 is a single axis stage

POLL_MS = 200  # how often the position display refreshes
MICRON_SCALE = 1000.0
DEFAULT_VEL_MICRONS_PER_SEC = 200.0
DEFAULT_ACCEL_MICRONS_PER_SEC2 = 500.0
DEFAULT_DECEL_MICRONS_PER_SEC2 = 500.0


class StageControlWindow(tk.Tk):
    def __init__(self, pidevice, axis):
        super().__init__()
        self.pidevice = pidevice
        self.axis = axis
        self.step_size = tk.DoubleVar(value=100.0)

        self.title('Q-521 Stage Control')
        self.resizable(False, False)

        self._apply_dark_theme()
        self._build_layout()
        self._refresh_readouts()   # kicks off the polling loop

    def _apply_dark_theme(self):
        bg = '#1e1e1e'
        fg = '#e0e0e0'
        field_bg = '#2d2d2d'
        accent = '#3a3a3a'
        highlight = '#4a90d9'
 
        self.configure(bg=bg)
 
        style = ttk.Style(self)
        style.theme_use('clam') 

        style.configure('.', background=bg, foreground=fg, fieldbackground=field_bg)
        style.configure('TFrame', background=bg)
        style.configure('TLabel', background=bg, foreground=fg)
        style.configure('TLabelframe', background=bg, foreground=fg)
        style.configure('TLabelframe.Label', background=bg, foreground=fg)
 
        style.configure('TButton', background=accent, foreground=fg, borderwidth=1, focuscolor=highlight)
        style.map('TButton',
                  background=[('active', highlight), ('pressed', highlight)],
                  foreground=[('active', '#ffffff')])
 
        style.configure('TEntry', fieldbackground=field_bg, foreground=fg, insertcolor=fg)

    # ---------- UI ----------
    def _build_layout(self):
        pad = {'padx': 8, 'pady': 4}

        # --- Position readout ---
        pos_frame = ttk.LabelFrame(self, text='Position')
        pos_frame.grid(row=0, column=0, columnspan=3, sticky='ew', **pad)

        self.pos_label = ttk.Label(pos_frame, text='-- µm', font=('Segoe UI', 14, 'bold'))
        self.pos_label.pack(padx=10, pady=6)

        self.status_label = ttk.Label(pos_frame, text='')
        self.status_label.pack(pady=(0, 6))

        # --- Travel range visual ---
        self.canvas_width = 360
        self.canvas_height = 60
        self.travel_min = -6000.0
        self.travel_max = 6000.0
 
        self.pos_canvas = tk.Canvas(pos_frame, width=self.canvas_width, height=self.canvas_height, 
                                    bg='#2d2d2d', highlightthickness=0)
        self.pos_canvas.pack(padx=10, pady=(0, 10))
 
        track_y = self.canvas_height // 2
        margin = 20
        self.track_left = margin
        self.track_right = self.canvas_width - margin
 
        self.pos_canvas.create_line(self.track_left, track_y, self.track_right, track_y,
                                     fill='#555555', width=4, capstyle='round')
        self.pos_canvas.create_text(self.track_left, track_y + 18, text='-6000µm',
                                     fill='#999999', font=('Segoe UI', 8))
        self.pos_canvas.create_text(self.track_right, track_y + 18, text='6000µm',
                                     fill='#999999', font=('Segoe UI', 8))
 
        self.marker = self.pos_canvas.create_oval(0, 0, 0, 0, fill='#4a90d9', outline='')
        self._update_marker(self.travel_min)


        # --- Step controls ---
        move_frame = ttk.LabelFrame(self, text='Move')
        move_frame.grid(row=1, column=0, columnspan=3, sticky='ew', **pad)

        ttk.Button(move_frame, text='<< To Min Limit', command=self.move_to_min).grid(row=0, column=0, **pad)
        ttk.Button(move_frame, text='- Step', command=self.step_negative).grid(row=0, column=1, **pad)
        ttk.Button(move_frame, text='+ Step', command=self.step_positive).grid(row=0, column=2, **pad)
        ttk.Button(move_frame, text='To Max Limit >>', command=self.move_to_max).grid(row=0, column=3, **pad)

        ttk.Label(move_frame, text='Step size (µm):').grid(row=1, column=1, sticky='e', **pad)
        step_entry = ttk.Entry(move_frame, textvariable=self.step_size, width=10)
        step_entry.grid(row=1, column=2, **pad)

        ttk.Button(move_frame, text='E-Stop', command=self.stop).grid(row=2, column=1, columnspan=2, **pad)
        ttk.Button(move_frame, text='Reference Axis', command=self.reference).grid(row=3, column=1, columnspan=2, **pad)

        # --- Go to absolute position ---
        goto_frame = ttk.LabelFrame(self, text='Go to position (µm)')
        goto_frame.grid(row=2, column=0, columnspan=3, sticky='ew', **pad)

        self.target_pos = tk.DoubleVar(value=0.0)
        ttk.Entry(goto_frame, textvariable=self.target_pos, width=10).grid(row=0, column=0, **pad)
        ttk.Button(goto_frame, text='Move', command=self.move_to_target).grid(row=0, column=1, **pad)

        # --- Motion parameters ---
        param_frame = ttk.LabelFrame(self, text='Motion Parameters')
        param_frame.grid(row=3, column=0, columnspan=3, sticky='ew', **pad)

        self.vel_var = tk.DoubleVar()
        self.acc_var = tk.DoubleVar()
        self.dec_var = tk.DoubleVar()
        self._load_current_params()

        ttk.Label(param_frame, text='Max Velocity (µm/s):').grid(row=0, column=0, sticky='e', **pad)
        ttk.Entry(param_frame, textvariable=self.vel_var, width=10).grid(row=0, column=1, **pad)

        ttk.Label(param_frame, text='Acceleration (µm/s²):').grid(row=1, column=0, sticky='e', **pad)
        ttk.Entry(param_frame, textvariable=self.acc_var, width=10).grid(row=1, column=1, **pad)

        ttk.Label(param_frame, text='Deceleration (µm/s²):').grid(row=2, column=0, sticky='e', **pad)
        ttk.Entry(param_frame, textvariable=self.dec_var, width=10).grid(row=2, column=1, **pad)

        ttk.Button(param_frame, text='Apply', command=self.apply_params).grid(row=3, column=0, columnspan=2, pady=6)

    # ---------- helpers ----------
    @staticmethod
    def _to_microns(value):
        return value * MICRON_SCALE

    @staticmethod
    def _from_microns(value):
        return value / MICRON_SCALE

    def _load_current_params(self):
        self.vel_var.set(DEFAULT_VEL_MICRONS_PER_SEC)
        self.acc_var.set(DEFAULT_ACCEL_MICRONS_PER_SEC2)
        self.dec_var.set(DEFAULT_DECEL_MICRONS_PER_SEC2)

    def _show_error(self, e):
        messagebox.showerror('Controller error', str(e))

    def _update_marker(self, pos):
        span = self.travel_max - self.travel_min
        if span <= 0:
            frac = 0.0
        else:
            frac = (pos - self.travel_min) / span
        frac = max(0.0, min(1.0, frac))   # clamp - readouts can overshoot slightly due to servo dither
 
        track_y = self.canvas_height // 2
        x = self.track_left + frac * (self.track_right - self.track_left)
        r = 8
        self.pos_canvas.coords(self.marker, x - r, track_y - r, x + r, track_y + r)

    def _refresh_readouts(self):
        try:
            pos = self.pidevice.qPOS(self.axis)[self.axis]
            self._update_marker(pos)
            self.pos_label.config(text='{:.3f} µm'.format(self._to_microns(pos)))

            moving = not self.pidevice.qONT(self.axis)[self.axis]
            self.status_label.config(text='moving...' if moving else 'on target')
        except Exception:
            pass  # don't spam error popups every poll cycle
        self.after(POLL_MS, self._refresh_readouts)

    # ---------- actions ----------
    def step_positive(self):
        self._safe(lambda: self.pidevice.MVR(self.axis, self._from_microns(self.step_size.get())))

    def step_negative(self):
        self._safe(lambda: self.pidevice.MVR(self.axis, -self._from_microns(self.step_size.get())))

    def move_to_target(self):
        self._safe(lambda: self.pidevice.MOV(self.axis, self._from_microns(self.target_pos.get())))

    def move_to_min(self):
        low = self.pidevice.qTMN(self.axis)[self.axis]
        self._safe(lambda: self.pidevice.MOV(self.axis, low))

    def move_to_max(self):
        high = self.pidevice.qTMX(self.axis)[self.axis]
        self._safe(lambda: self.pidevice.MOV(self.axis, high))

    def stop(self):
        # HLT decelerates to a stop on this axis; use STP() for an all-axis stop.
        self._safe(lambda: self.pidevice.HLT(self.axis))

    def reference(self):
        def do_ref():
            self.pidevice.FRF(self.axis)
        self._safe(do_ref)

    def apply_params(self):
        def do_apply():
            self.pidevice.VEL(self.axis, self._from_microns(self.vel_var.get()))
            self.pidevice.ACC(self.axis, self._from_microns(self.acc_var.get()))
            self.pidevice.DEC(self.axis, self._from_microns(self.dec_var.get()))
        self._safe(do_apply)

    def _safe(self, fn):
        try:
            fn()
        except Exception as e:
            self._show_error(e)


def connect_and_initialize():
    pidevice = GCSDevice(CONTROLLER_NAME)
    pidevice.InterfaceSetupDlg()

    print('connected: {}'.format(pidevice.qIDN().strip()))
    if pidevice.HasqVER():
        print('version info:\n{}'.format(pidevice.qVER().strip()))

    pitools.startup(pidevice, stages=STAGES, refmodes=REFMODES)
    return pidevice


def main():
    pidevice = connect_and_initialize()
    try:
        app = StageControlWindow(pidevice, AXIS)
        app.mainloop() # window stays open until the user closes it
    finally:
        pidevice.CloseConnection() # runs once the window is closed


if __name__ == '__main__':
    main()
