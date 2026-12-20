import threading
import time

from kirabridge.midi_poller import MidiPoller


class Queue:
    def __init__(self):
        self.items, self.fail = [], False

    def get_message(self):
        if self.fail:
            raise OSError("port closed")
        return (self.items.pop(0), 0.0) if self.items else None


def test_messages_are_delivered_in_order_per_input():
    poller, handle, seen = MidiPoller(), Queue(), []
    poller.add("a", handle, seen.append)
    handle.items += [[0x90, 1, 1], [0x80, 1, 0]]
    assert poller.flush() and seen == [[0x90, 1, 1], [0x80, 1, 0]]
    poller.close()


def test_remove_waits_for_a_running_callback_and_stops_delivery():
    poller, handle = MidiPoller(), Queue()
    inside, release, seen = threading.Event(), threading.Event(), []

    def slow(message):
        inside.set()
        release.wait(2)
        seen.append(message)

    poller.add("a", handle, slow)
    handle.items.append([0x90, 1, 1])
    assert inside.wait(2)
    done = threading.Event()
    threading.Thread(target=lambda: (poller.remove("a"), done.set())).start()
    time.sleep(0.05)
    assert not done.is_set()  # remove() must not return while the callback runs
    release.set()
    assert done.wait(2) and seen == [[0x90, 1, 1]]
    handle.items.append([0x90, 2, 2])
    time.sleep(0.02)
    assert seen == [[0x90, 1, 1]]  # nothing after removal
    poller.close()


def test_a_failing_port_is_dropped_without_stopping_the_others():
    poller, bad, good, seen = MidiPoller(), Queue(), Queue(), []
    poller.add("bad", bad, seen.append)
    poller.add("good", good, seen.append)
    bad.fail = True
    good.items.append([0xB0, 1, 2])
    assert poller.flush() and seen == [[0xB0, 1, 2]]
    assert poller.keys() == ["good"]
    poller.close()


def test_a_raising_callback_is_not_a_crash_of_the_thread():
    poller, handle, seen = MidiPoller(), Queue(), []

    def boom(message):
        raise RuntimeError("callback bug")

    poller.add("a", handle, boom)
    poller.add("b", Queue(), seen.append)
    handle.items.append([0x90, 1, 1])
    assert poller.flush()
    other = Queue()
    poller.add("c", other, seen.append)
    other.items.append([0x90, 5, 5])
    assert poller.flush() and seen == [[0x90, 5, 5]]
    poller.close()


def test_the_thread_restarts_after_close():
    poller, handle, seen = MidiPoller(), Queue(), []
    poller.add("a", handle, seen.append)
    poller.close()
    poller.add("a", handle, seen.append)
    handle.items.append([0x90, 9, 9])
    assert poller.flush() and seen == [[0x90, 9, 9]]
    poller.close()
