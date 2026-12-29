//! Placement, visibility and input passthrough of the companion window.
use super::*;

/// Keep the visible footprint in sync with the native hit area. Resizing does not undo a temporary hide.
pub(super) fn apply_look(app: &AppHandle, before: &Settings, after: &Settings) {
    if before.switches_mascot(after) {
        app.state::<Core>().mascot_away.lock().unwrap().switched();
    }
    if before.mascot_size != after.mascot_size {
        let size = after.mascot_size.pixels();
        if let Some(window) = window(app, MASCOT) {
            if window.set_size(LogicalSize::new(size, size)).is_ok() {
                *app.state::<Core>().mascot_size.lock().unwrap() = size;
            }
        }
    }
    if before.switches_mascot(after) || before.mascot_size != after.mascot_size {
        place_mascot(app);
    }
}

/// The screen the mascot goes to, and its place there.
pub(super) fn origin_of_mascot(mascot: &WebviewWindow, core: &Core) -> Option<(Area, (f64, f64))> {
    let (home, _) = work_area(mascot)?;
    let spot = *core.mascot_spot.lock().unwrap();
    let areas = work_areas(mascot);
    let size = *core.mascot_size.lock().unwrap();
    Some((mascot_area(spot, home, &areas), mascot_origin(spot, home, &areas, size)))
}

pub(super) fn move_mascot(mascot: &WebviewWindow, core: &Core) {
    if let Some((area, (x, y))) = origin_of_mascot(mascot, core) {
        let _ = mascot.set_position(desktop_position(area, x, y));
    }
}

/// Shows the mascot in its corner or where it was dragged, or hides it, as its switch, its menu and the desktop ask.
pub(super) fn place_mascot(app: &AppHandle) {
    let Some(mascot) = window(app, MASCOT) else { return };
    let core = app.state::<Core>();
    let can_draw = see_through(&mascot.as_ref().window());
    let away = *core.mascot_away.lock().unwrap();
    let visible = mascot_shows(core.store.load().show_mascot, can_draw, away);
    let _ = app.emit_to(MASCOT, "mascot-visible", visible);
    if visible {
        move_mascot(&mascot, &core);
        let _ = overlay_window::show(&mascot.as_ref().window());
        // Queued after the show, which Linux needs (tao#1409); asked here, a window just shown may still say hidden.
        let ring = core.marks.lock().unwrap().ring;
        let_clicks_past(&mascot, ring.agent_clicks());
    } else {
        let _ = mascot.hide();
    }
}

/// The agent's clicks go through the mascot while it acts; yours land on it the rest of the time.
pub(super) fn let_agent_click_past_mascot(app: &AppHandle, ring: Ring) {
    let Some(mascot) = window(app, MASCOT) else { return };
    if mascot.is_visible().is_ok_and(|shown| shown) {
        let_clicks_past(&mascot, ring.agent_clicks());
    }
}

pub(super) fn let_clicks_past(mascot: &WebviewWindow, on: bool) {
    if let Err(error) = overlay_window::pass_clicks(&mascot.as_ref().window(), on) {
        eprintln!("OpenHandrail: could not change whether the mascot takes clicks: {error}");
    }
}
