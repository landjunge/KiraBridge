use std::ffi::OsString;

#[derive(Debug, Eq, PartialEq)]
pub(crate) enum Mode {
    App,
    Worker,
    ReviewRefused,
}

/// The ordinary AppKit entry point also requires the entire argument tail to
/// be exactly `--system-operation`; every other tail is an app invocation.
pub(crate) fn select(review: bool, arguments: impl IntoIterator<Item = OsString>) -> Mode {
    if review {
        return Mode::ReviewRefused;
    }
    let mut args = arguments.into_iter();
    if args.next().is_some_and(|arg| arg == "--system-operation") && args.next().is_none() {
        Mode::Worker
    } else {
        Mode::App
    }
}

#[cfg(test)]
mod tests {
    use super::{Mode, select};
    use std::{ffi::OsString, os::unix::ffi::OsStringExt};

    fn mode(review: bool, args: &[&str]) -> Mode {
        select(review, args.iter().map(OsString::from))
    }

    #[test]
    fn only_the_exact_worker_tail_can_enter_stdio_mode() {
        assert_eq!(mode(false, &["--system-operation"]), Mode::Worker);
        for args in [
            [].as_slice(),
            &["--unknown"],
            &["--system-operation=family.window.switch"],
            &["--system-operation", "--system-operation"],
            &["--system-operation", "family.window.switch"],
            &["--", "--system-operation"],
            &["--snapshot", "--system-operation"],
        ] {
            assert_eq!(mode(false, args), Mode::App);
        }
        assert_eq!(select(false, [OsString::from_vec(vec![0xff])]), Mode::App);
    }

    #[test]
    fn review_refuses_before_even_examining_the_argument_tail() {
        assert_eq!(mode(true, &[]), Mode::ReviewRefused);
        assert_eq!(mode(true, &["--system-operation"]), Mode::ReviewRefused);
        assert_eq!(
            select(
                true,
                std::iter::from_fn(|| panic!("review examined its argv"))
            ),
            Mode::ReviewRefused
        );
    }
}
