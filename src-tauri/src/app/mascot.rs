//! Placement, visibility and input passthrough of the companion window.
use super::*;

/// As `.mascot` in glass.css: the picture and its shadow, no larger, since the window takes clicks everywhere it covers.
pub(super) const MASCOT_PX: f64 = 136.0;

/// Shows or hides the mascot, only when its own setting changed.
pub(super) fn apply_look(app: &AppHandle, before: &Settings, after: &Settings) {
    if before.switches_mascot(after) {
        app.state::<Core>().mascot_away.lock().unwrap().switched();
        place_mascot(app);
    }
}

/// The screen the mascot goes to, and its place there.
pub(super) fn origin_of_mascot(mascot: &WebviewWindow, core: &Core) -> Option<(Area, (f64, f64))> {
    let (home, _) = work_area(mascot)?;
    let spot = *core.mascot_spot.lock().unwrap();
    let areas = work_areas(mascot);
    Some((mascot_area(spot, home, &areas), mascot_origin(spot, home, &areas, MASCOT_PX)))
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
    if mascot_shows(core.store.load().show_mascot, can_draw, away) {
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
