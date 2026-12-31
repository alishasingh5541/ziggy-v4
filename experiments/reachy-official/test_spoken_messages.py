"""The fixed sentences Ziggy says. No speaker, robot or model is used."""
import re
import string
import unittest
from pathlib import Path

import spoken_messages
from spoken_messages import ENGLISH_ONLY, LANGUAGES, TEXT, code, review_sheet, say

HERE=Path(__file__).resolve().parent
# Words that send a listener to something they may not be able to see or reach.
SCREEN=('dashboard','native ziggy','settings page','screen','browser','click','keyboard',
        'pantalla','tablero','navegador','teclado','डैशबोर्ड','स्क्रीन','ब्राउज़र')


def fields(text):
    return sorted(name for _,name,_,_ in string.Formatter().parse(text) if name)


class Catalogue(unittest.TestCase):
    def test_every_sentence_exists_in_every_language_or_is_listed_as_english_only(self):
        for name,texts in TEXT.items():
            if name in ENGLISH_ONLY:
                self.assertEqual(set(texts),{'en'},name)
            else:
                self.assertEqual(set(texts),set(LANGUAGES),name)
                self.assertEqual(len(set(texts.values())),len(LANGUAGES),name)
        # The gaps are known and few. A new one must be a decision, not an accident.
        self.assertEqual(ENGLISH_ONLY,{'head.not_still','lookups.off'})

    def test_sentences_are_whole_and_use_the_same_blanks_in_every_language(self):
        for name,texts in TEXT.items():
            for language,text in texts.items():
                self.assertEqual(text,text.strip(),(name,language))
                self.assertTrue(text,(name,language))
                self.assertNotIn('  ',text,(name,language))
                self.assertEqual(fields(text),fields(texts['en']),(name,language))

    def test_hindi_is_written_in_devanagari_and_spanish_is_not_english(self):
        for name,texts in TEXT.items():
            if name in ENGLISH_ONLY:
                continue
            self.assertRegex(texts['hi'],'[\u0900-\u097f]',name)
            self.assertNotRegex(texts['en']+texts['es'],'[\u0900-\u097f]',name)

    def test_no_sentence_sends_the_listener_to_a_screen(self):
        for name,texts in TEXT.items():
            for language,text in texts.items():
                for word in SCREEN:
                    self.assertNotIn(word,text.lower(),(name,language))

    def test_nothing_promises_a_call_for_help(self):
        # Alerts are simulated. No sentence may suggest that someone was contacted.
        for name in ('abilities','help.cannot_call','alert.already_active','alert.unconfirmed'):
            self.assertRegex(TEXT[name]['en'],r"can't call|haven't called|No one has been called",name)

    def test_language_is_taken_from_a_code_or_a_full_locale(self):
        self.assertEqual([code(value) for value in ('hi','hi_IN','HI_in','es_ES','en_US','fr_FR','',None)],
                         ['hi','hi','hi','es','en','en','en','en'])
        self.assertEqual(say('glad','es_ES'),'Me alegro.')
        self.assertEqual(say('glad','fr_FR'),say('glad'))
        self.assertEqual(say('lookups.off','hi_IN'),TEXT['lookups.off']['en'])

    def test_blanks_are_filled_and_an_unknown_name_is_an_error(self):
        self.assertEqual(say('duration.minutes','en',n=4),'about 4 minutes')
        self.assertIn('Ziggy, turn the camera on',say('camera.how','en',phrase=say('camera.phrase','en')))
        with self.assertRaises(KeyError):
            say('no.such.sentence')

    def test_every_name_the_code_asks_for_exists(self):
        asked=set()
        for source in HERE.glob('*.py'):
            if source.name.startswith('test_') or source.name=='spoken_messages.py':
                continue
            for line in source.read_text().splitlines():
                if 'say(' in line:
                    # Dotted names only. A name ending in a dot is completed at run time.
                    asked.update(re.findall(r"'([a-z_]+\.[a-z_.]*)'",line))
        self.assertGreater(len(asked),20)
        for name in asked:
            if name.endswith('.'):
                self.assertTrue([known for known in TEXT if known.startswith(name)],name)
            else:
                self.assertIn(name,TEXT)

    def test_the_review_sheet_lists_every_sentence_in_every_language(self):
        sheet=review_sheet()
        for name,texts in TEXT.items():
            self.assertIn('## '+name,sheet)
            for text in texts.values():
                self.assertIn(text,sheet)
        self.assertEqual(sheet.count('(not written yet, English is used)'),2*len(ENGLISH_ONLY))


if __name__=='__main__':unittest.main()
