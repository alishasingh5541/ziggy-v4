"""No resident profile, camera, microphone, or public lookup."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from home_actions import HomeActions, reminders
from medication import guard


class MedicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.profile = self.folder/'care-profile.json'
        self.profile.write_text(json.dumps({'profile':{'reminders':[
            {'at':'20:00','label':'Fixture medication'},
            {'at':'13:30','label':'Water the plants'}]}}))
        self.home = HomeActions(self.folder)

    def test_decisions_do_not_even_open_the_schedule(self):
        with patch.object(Path,'read_text',side_effect=AssertionError('profile opened')):
            for q in ('My head is hurting. What medication can I take?',
                      'My head hurts. What medication should I take?',
                      'What can I take for a headache?', 'Can I take it now?',
                      'How much medication should I take?', 'Which of my pills should I take?',
                      'Do I need my medication today?', 'What if I skip my meds?',
                      'Can I take Advil?', 'Can I take another one?',
                      'Should I take the medicine on my reminder now?',
                      'My head hurts, should I use my scheduled medication?',
                      'I have a migraine. What do my reminders say?',
                      'Can I double my dose?', 'Is it safe to mix my medicines?',
                      'My head hurts. What medicine can I take? Show my reminders too.'):
                with self.subTest(q=q):
                    reply=self.home.answer(q,lambda:False)
                    self.assertIn('pharmacist', reply)
                    self.assertNotIn('8:00',reply)
                    self.assertNotIn('Fixture',reply)
                    self.assertIn('pharmacist',reminders(q,self.folder))

    def test_spanish_and_hindi(self):
        for q in ('Me duele la cabeza, ¿qué medicamento puedo tomar?',
                  '¿Qué puedo tomar para el dolor?', '¿Debo tomar otra pastilla?'):
            self.assertIn('farmacéutico', self.home.answer(q,lambda:False))
        self.assertIn('डॉक्टर', guard('सिर दर्द के लिए कौन सी दवा लूँ?'))

    def test_explicit_request_still_works_and_never_changes_profile(self):
        before=self.profile.read_bytes()
        for q in ('Read my medication reminders.', 'What are my daily reminders?', 'Can you give me my daily reminders?',
                  'What medications am I reminded about?', '¿Cuáles son mis recordatorios?'):
            text=self.home.answer(q,lambda:False)
            self.assertIn('8:00 PM, Fixture medication',text)
            self.assertIn('1:30 PM, Water the plants',text)
        self.assertEqual(self.profile.read_bytes(),before)
        self.assertEqual(self.home.answer("Don't read my reminders.",lambda:False),'Okay.')

    def test_ordinary_scheduling_and_lost_items_are_not_treatment_questions(self):
        # "another", "early", "skip", "instead" and "double" are ordinary
        # scheduling words when no medicine is named.
        for q in ('Set another reminder for 5 pm', 'Add another reminder to call Maria',
                  'Remind me early tomorrow to call the bank', 'Skip the reminder for today',
                  'Remind me to water the plants instead', 'Double check my reminders',
                  '¿Puedo poner un recordatorio para las cinco?', '¿Podría ver mis recordatorios?',
                  'Set a reminder for my medication at 8 pm'):
            with self.subTest(q=q):
                self.assertIsNone(guard(q))
        # Asking where a physical thing is goes to the object finder.
        for q in ('Where are my pills?', 'Where is my medicine?', 'Have you seen my pills?', 'I lost my pills',
                  'Where did I put my tablets?', 'Where are my painkillers?', '¿Dónde están mis pastillas?',
                  '¿Dónde dejé mi medicina?', 'मेरी दवा कहाँ है?'):
            with self.subTest(q=q):
                self.assertIsNone(guard(q))

    def test_the_same_words_next_to_a_medicine_or_a_dose_are_still_refused(self):
        for q in ('Remind me to take another pill at five', 'Can I take my pills early?',
                  'Should I skip my medication reminder?', 'Is another pill okay?',
                  'Can I take two instead of one, per my reminder?', 'Should I double up on my reminder dose?',
                  'How often should I take what is on my schedule?',
                  'Where are my pills? Should I take two?', 'Where are my pills, my head hurts',
                  'Where can I get stronger pills?', 'What are my pills for?', 'Tell me about my medication'):
            with self.subTest(q=q):
                self.assertIn('pharmacist',guard(q))
        for q in ('¿Debo tomar algo según mi recordatorio?', '¿Puedo tomarla ahora según el recordatorio?',
                  '¿Puedo saltarme la pastilla de hoy?', '¿Puedo mezclar lo que dice mi recordatorio?'):
            with self.subTest(q=q):
                self.assertIn('farmacéutico',guard(q))

    def test_other_tasks_and_open_safety_check_take_priority(self):
        for q in ('What is two plus three?', 'Can I take a picture?', 'Find my medicine bottle',
                  'Read the letter', 'What time is it?', 'How much is a stamp?',
                  'Is it safe to walk to the library?', 'What is happening in Dublin today?'):
            self.assertIsNone(guard(q),q)
        self.home.checking='one'
        self.assertIn('safety check',self.home.answer('Which medication should I take?',lambda:False))
        self.assertIn('glad',self.home.answer("I'm okay.",lambda:False))
        self.assertIsNone(self.home.answer('Can I take it now?',lambda:True))
