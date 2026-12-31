"""Messages spoken when something fails. No robot, camera, microphone or model."""
import ast
from pathlib import Path
import tempfile
import unittest

import voice_commands as voice
from home_actions import HomeActions, camera_paused
from local_questions import PublicQuestions

HERE=Path(__file__).parent
# Words that only help someone who can see and reach the control page.
SCREEN=('dashboard','native ziggy','video monitoring','settings page','pantalla','tablero','डैशबोर्ड')
SPOKEN=('home_actions.py','local_questions.py','reminder_changes.py','voice_commands.py','room_search.py',
        'camera_health.py','medication.py')


def replies(path):
    """String literals a function returns or assigns, which is how replies are written here."""
    found=[]
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node,(ast.Return,ast.Assign)) and node.value is not None:
            for part in ast.walk(node.value):
                if isinstance(part,ast.Constant) and isinstance(part.value,str) and ' ' in part.value:
                    found.append(part.value)
    return found


class SpokenErrors(unittest.TestCase):
    def test_no_reply_sends_the_listener_to_a_screen(self):
        for name in SPOKEN:
            for text in replies(HERE/name):
                for word in SCREEN:
                    with self.subTest(file=name,text=text[:60]):
                        self.assertNotIn(word,text.casefold())

    def test_no_camera_says_so_in_each_language(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home=HomeActions(Path(folder.name))
        self.assertIsNone(home.connection)
        cases=(('Read this letter','en_US',"couldn't use my camera"),('Lee esta carta','es_ES','no puedo usar la cámara'),
               ('यह पत्र पढ़ो','hi_IN','कैमरा इस्तेमाल नहीं'))
        for question,locale,expected in cases:
            self.assertIn(expected,home.answer(question,lambda:False,read_document=True,room_locale=locale))
        home.resolve_item=lambda question,cancelled:'keys'
        self.assertIn('look around the room',home.answer('Where are my keys?',lambda:False,room='find'))
        self.assertIn('mirar la habitación',home.answer('¿Dónde están mis llaves?',lambda:False,room='find',
                                                       room_locale='es_ES'))

    def test_paused_camera_says_how_to_turn_it_on_by_voice(self):
        for locale,phrase in (('en_US','Ziggy, turn the camera on'),('es_ES','Ziggy, enciende la cámara'),
                              ('hi_IN','ज़िगी, कैमरा चालू करो')):
            self.assertIn(phrase,camera_paused(locale))
            # The phrase it teaches is one the command parser accepts.
            self.assertTrue(voice.video_on_command(phrase))
        self.assertEqual(camera_paused(''),camera_paused('en_US'))

    def test_lookups_off_names_who_can_turn_them_on(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        service=PublicQuestions(Path(folder.name),lambda payload,key:{})
        self.addCleanup(service.cloud.pool.shutdown)
        reply=service.answer('What is the weather today?',lambda:False)
        self.assertIn('turned off',reply)
        self.assertIn('person who set me up',reply)

    def test_refused_sleep_and_wake_say_what_to_do_by_voice(self):
        self.assertIn('still listening',voice.standby_failed('sleep','en'))
        self.assertIn('video is still on',voice.standby_failed('sleep','en'))
        self.assertIn('Ziggy, wake up',voice.standby_failed('wake','en'))
        self.assertIn('Sigo escuchando',voice.standby_failed('sleep','es'))
        self.assertIn('सुन रहा हूँ',voice.standby_failed('sleep','hi'))


if __name__=='__main__':
    unittest.main()
