Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "C:\Users\ex_sw\gemini-translate"
sh.Run "pythonw.exe ""C:\Users\ex_sw\gemini-translate\gemini_translate.py""", 0, False
