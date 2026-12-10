//! Continue after Wry has returned from its synchronous platform callback.

use std::ffi::c_void;

unsafe extern "C" {
    fn kirabridge_tauri_next_main_turn(
        context: *mut c_void,
        run: unsafe extern "C" fn(*mut c_void),
    );
}

type Task = Box<dyn FnOnce() + Send>;

pub(crate) fn next_main_turn(task: impl FnOnce() + Send + 'static) {
    let task: Task = Box::new(task);
    let context = Box::into_raw(Box::new(task)).cast();
    // The main queue returns this allocation exactly once.
    unsafe { kirabridge_tauri_next_main_turn(context, run_task) };
}

unsafe extern "C" fn run_task(context: *mut c_void) {
    let task = *unsafe { Box::from_raw(context.cast::<Task>()) };
    task();
}
