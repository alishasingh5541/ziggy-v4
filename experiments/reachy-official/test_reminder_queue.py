"""The client must not queue the same reminder twice. No robot or speech."""
import unittest

from services import ReminderQueue


class Queueing(unittest.TestCase):
    def setUp(self):
        self.queue=ReminderQueue()
        self.plants=dict(id='2026-12-10|18:30|water the plants',text='Water the plants.',reminder=True)

    def test_an_offer_repeated_while_waiting_is_ignored(self):
        self.assertTrue(self.queue.offer(self.plants))
        self.assertFalse(self.queue.offer(dict(self.plants)))
        self.assertEqual(self.queue.get(),self.plants)
        self.assertTrue(self.queue.empty())

    def test_an_offer_that_arrives_after_playback_is_ignored(self):
        self.queue.offer(self.plants)
        item=self.queue.get()
        self.queue.done(item,True)
        self.assertFalse(self.queue.offer(dict(self.plants)))
        self.assertTrue(self.queue.empty())

    def test_a_reminder_that_was_given_up_can_be_offered_again(self):
        self.queue.offer(self.plants)
        item=self.queue.get()
        self.queue.again(dict(item,retries=1))
        self.assertFalse(self.queue.offer(dict(self.plants)))
        self.queue.done(self.queue.get(),False)
        self.assertTrue(self.queue.offer(dict(self.plants)))
        self.assertFalse(self.queue.empty())

    def test_only_recent_playbacks_are_remembered(self):
        for number in range(80):
            item=dict(id=str(number))
            self.queue.offer(item)
            self.queue.done(self.queue.get(),True)
        self.assertEqual(len(self.queue.said),64)
        self.assertTrue(self.queue.offer(dict(id='0')))
        self.assertFalse(self.queue.offer(dict(id='79')))


if __name__=='__main__':
    unittest.main()
