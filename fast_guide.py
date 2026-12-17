import os, threading, time
import cv2
import pyttsx3
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()
key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
client = genai.Client(api_key=key)
caption = "Starting..."
busy = False

def describe(frame):
    global caption, busy
    try:
        small = cv2.resize(frame, (640, int(frame.shape[0] * 640 / frame.shape[1])))
        jpg = cv2.imencode(".jpg", small)[1].tobytes()
        reply = client.models.generate_content(
            model="gemini-flash-latest",
            contents=[
                types.Part.from_bytes(data=jpg, mime_type="image/jpeg"),
                "You guide a blind person. In under 12 words, say what is ahead and where.",
            ],
        )
        caption = (reply.text or "").strip()
        print(caption)
        voice = pyttsx3.init()
        voice.say(caption)
        voice.runAndWait()
    except Exception as e:
        caption = "Error, see terminal"
        print(e)
    finally:
        busy = False

cam = cv2.VideoCapture(0, cv2.CAP_DSHOW)
last = 0
while True:
    ok, frame = cam.read()
    if not ok:
        print("Camera not found")
        break
    if not busy and time.time() - last > 4:
        busy, last = True, time.time()
        threading.Thread(target=describe, args=(frame.copy(),), daemon=True).start()
    cv2.putText(frame, caption[:60], (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
    cv2.imshow("Blind Glass", frame)
    if cv2.waitKey(1) & 0xFF == ord("q"):
        break
cam.release()
cv2.destroyAllWindows()