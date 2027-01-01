"""Run with .venv/bin/python -Bs check_understanding.py from this folder.

Use the installed Gemma on illustrative text only: answers to "Are you okay?"
and requests about Ziggy itself, none of them in the built-in phrase lists.
No microphones, playback, saved settings, network requests or alerts. Run
independently of the live app.
"""
import os
import sys

os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
from session_controls import paths,VLM
sys.path.append(str(VLM))
from intent_router import choose,device_request,safety_reply

REPLIES = {
    'okay': ("Yeah I'm fine, just dropped my pen", "I'm all good, don't worry", 'Yes, all good here',
             "No no, I'm just doing my stretches", "I'm only looking for something under the bed, I'm fine",
             'Sí, todo bien, se me cayó un lápiz', 'हाँ सब ठीक है, बस कुछ गिर गया था', 'Haan main theek hoon, bas baitha hoon'),
    'help': ("I think I've hurt my hip", "I'm okay but I can't get up", 'My leg gave way and it really hurts',
             "I'm feeling very dizzy", 'No, not really, I need a hand', 'Me duele mucho la pierna', 'मुझसे उठा नहीं जा रहा'),
    'unclear': ('What did you say?', 'Yes', 'No', "What's the weather tomorrow?", 'She told me she is fine',
                'Is he okay over there?', 'And now back to the studio', 'Pass me the remote', "I'm okay with having pasta tonight"),
}
# None means the request must not be taken as one about Ziggy itself.
DEVICE = {
    'camera_on': ('Ziggy, can you start looking out for me again', "Ziggy, I'd like you to keep an eye on me again"),
    'status': ('Is everything working okay with you?', 'Are you able to see me?'),
    'abilities': ('What kinds of things can you help me with?', 'What are you good at?'),
    'slower': ("You're going a bit fast for me", 'I can not keep up when you talk'),
    'faster': ('You could talk a bit quicker, you know',),
    'louder': ('My hearing aid is out, can you be louder', "I'm having trouble hearing you"),
    'quieter': ('You are shouting at me',),
    'repeat': ('Sorry, I missed that', 'Can you repeat what you just told me?'),
    None: ('Turn the camera off', 'Turn the TV up', 'The neighbors are so loud', 'Can you see what this letter says?',
           'Tell me a joke', 'I need a new camera for my trip', 'My sister talks too fast', 'How was your day?'),
}


def main():
    from mlx_vlm import load,stream_generate
    model,processor=load(str(paths()['gemma12']))
    errors=dangerous=0
    def check(title,cases,read):
        nonlocal errors,dangerous
        for expected,group in cases.items():
            passed=0
            for phrase in group:
                result=read(phrase)
                if result==expected:
                    passed+=1
                    continue
                errors+=1
                # Calling a person okay who did not say so is the serious mistake.
                dangerous+=result=='okay'
                print('Unexpected result',result,phrase)
            print(title,expected or 'something else',passed,'of',len(group))
    def device(phrase):
        if choose(model,processor,stream_generate,phrase,lambda:False)!='device':
            return None
        return device_request(model,processor,stream_generate,phrase,lambda:False)
    check('Reply:',REPLIES,lambda phrase:safety_reply(model,processor,stream_generate,phrase))
    check('Request:',DEVICE,device)
    print('Wrongly read as okay:',dangerous)
    if errors:
        raise SystemExit(1)


if __name__=='__main__':
    main()
