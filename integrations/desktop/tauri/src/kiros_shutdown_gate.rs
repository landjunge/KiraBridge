#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum Intent {
    Window,
    Application,
}

/// One native drain can satisfy either close request. A later Quit promotes
/// the pending result without issuing another drain.
#[derive(Default)]
pub(crate) struct PendingClose(Option<Intent>);

impl PendingClose {
    pub(crate) fn request(&mut self, requested: Intent) -> bool {
        let schedule = self.0.is_none();
        if schedule || requested == Intent::Application {
            self.0 = Some(requested);
        }
        schedule
    }

    pub(crate) fn complete(&mut self) -> Option<Intent> {
        self.0.take()
    }
}

#[cfg(test)]
mod tests {
    use super::{Intent, PendingClose};

    #[test]
    fn closing_window_upgrades_to_quit_without_another_drain() {
        let mut pending = PendingClose::default();
        assert!(pending.request(Intent::Window));
        assert!(!pending.request(Intent::Window));
        assert!(!pending.request(Intent::Application));
        assert!(!pending.request(Intent::Window));
        assert_eq!(pending.complete(), Some(Intent::Application));
        assert_eq!(pending.complete(), None);
    }

    #[test]
    fn a_completed_or_unscheduled_drain_leaves_no_pending_intent() {
        let mut pending = PendingClose::default();
        assert!(pending.request(Intent::Window));
        assert_eq!(pending.complete(), Some(Intent::Window));
        assert!(pending.request(Intent::Application));
        assert!(!pending.request(Intent::Application));
        assert_eq!(pending.complete(), Some(Intent::Application));
        assert_eq!(pending.complete(), None);
    }
}
