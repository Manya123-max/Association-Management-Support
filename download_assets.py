import urllib.request
import json
import os

items = [
    {
        "id": "asset-stub-assets_f035d2d9b00044f590f1aa0b1694b25a",
        "title": "Design System",
        "type": "design_system"
    },
    {
        "id": "488559af7e5f464fac698b5356fdb15f",
        "title": "Professional corporate headshot of an IT support engineer specialist",
        "screenshot_url": "https://lh3.googleusercontent.com/aida/AEtjO1VUsk8cYkMYgUibXrN_NZ2WDCieM7jkTFhZjWReV00urS9ozdbZKNCInl9LwAJuQhlQVQdyO_4G48GHao8al8VPhVtb5d0hmpiL1Hqx6JlUDUGAO2gRM3S1RGSnCso-do1aD0hycRfD2NBwXNuLx2E3EXFr1OoFbQ7jW_abs84_ZPVOaZdCteNCHmsphZOqYv1t_4dNS1CGENDyBV8BPzc0latYcgPaxrZmNWhRXxIUQswQV8Jxit-mMlI",
        "screenshot_filename": "downloads/2_Headshot_screenshot.png"
    },
    {
        "id": "63335d6453294bdb83224fc96e90e098",
        "title": "AI Managed Services Console Logo",
        "screenshot_url": "https://lh3.googleusercontent.com/aida/AEtjO1VhqsLNfr-WwKeqebg3QtSAZXV6lMoJBdgIC0cSDM84WpVk0x_NyRO2wBkhFS1eiz7QtknCZ3FMtFFhV4GRzv_LNlEgdywWXVL5LXoVetPJD4M6ZrFevetihhjP_hJFBo0cHSMcx_LaNxRrIKocqWSFvKN9x0GlfTEk14pGecoE1OvxZJckId6neSkj2hix3NsHUKoiadl9T7-BcMdWEjBLEXpeVImkXTwDUVLPI6BSSSv91X_VOlAquMyv",
        "screenshot_filename": "downloads/3_Logo_screenshot.png",
        "code_url": "https://contribution.usercontent.google.com/download?c=CgthaWRhX2NvZGVmeBJ8Eh1hcHBfY29tcGFuaW9uX2dlbmVyYXRlZF9maWxlcxpbCiVodG1sXzAwMDY1YWEyMjhlNDVkMzEwN2UwMDVhNzU1MzFjNmFkEgsSBxDKtuev8hIYAZIBJAoKcHJvamVjdF9pZBIWQhQxNDUyNDg5MzE2Mzg0MzY4OTQ5Mg&filename=&opi=89354086",
        "code_filename": "downloads/3_Logo_code.svg"
    },
    {
        "id": "8b75c180057a44529769ac86c24a660b",
        "title": "JIRA-1024 Resolution Workspace",
        "screenshot_url": "https://lh3.googleusercontent.com/aida/AEtjO1U6-AJ73IP8bxXh3Y3ZlWNHLypJIwaVxILd7ZpA-1xscVw5ai4gUEZgZbQfSoyVnpoRp3BhEOfCZ7ESJCiwdjLZ3e9iTqtBS1dyz5LJSF1SlcqW_SjJO2c-_mFAQLcd6mCzw_gLFh1uthRo0pVmn-l74NB3vsjAodhw8G8KQ0YON61Dh4hugEe7xao1lWALp3c6GppHUZLFc9PulydlhCqb--cvjONq_If7qEysRsplqQ0ZhNdoKKnsycr_",
        "screenshot_filename": "downloads/4_JIRA-1024_Resolution_Workspace_screenshot.png",
        "code_url": "https://contribution.usercontent.google.com/download?c=CgthaWRhX2NvZGVmeBJ8Eh1hcHBfY29tcGFuaW9uX2dlbmVyYXRlZF9maWxlcxpbCiVodG1sXzAwMDY1YWEyMzJlMmM0YWIwMmE5YjZhZWE1MzhjNjNkEgsSBxDKtuev8hIYAZIBJAoKcHJvamVjdF9pZBIWQhQxNDUyNDg5MzE2Mzg0MzY4OTQ5Mg&filename=&opi=89354086",
        "code_filename": "downloads/4_JIRA-1024_Resolution_Workspace_code.html"
    },
    {
        "id": "cde37fc5ea28465291a7d35085a2fb51",
        "title": "AI Operations Dashboard",
        "screenshot_url": "https://lh3.googleusercontent.com/aida/AEtjO1Wy5kMCDXCZrJR057uVaFc6MXT5WKfYynPbH9CdSzNkZKJsL-PzVqgZsPSN49Xyql1ufvgZ2y_3sLaINzvFrfleUjxuYunrcgGOgNZHpOlYlDsip5Wdd8y_tqUfKBCi1MnhxclGdGV1do6CjSzAYNJKJJSgFMEQosM1GuGQwDCaNK6YzPocVzYvofNJFfnd5LRkcFOjyS72H9E_YqBy_3oYcVqiKGvEGSahPmgIq1sjvJnlijjXvHG2ujpN",
        "screenshot_filename": "downloads/5_AI_Operations_Dashboard_screenshot.png",
        "code_url": "https://contribution.usercontent.google.com/download?c=CgthaWRhX2NvZGVmeBJ8Eh1hcHBfY29tcGFuaW9uX2dlbmVyYXRlZF9maWxlcxpbCiVodG1sXzAwMDY1YWEyMzM1YzE4MDAwNTIyYTEwODg3MDJkNzdmEgsSBxDKtuev8hIYAZIBJAoKcHJvamVjdF9pZBIWQhQxNDUyNDg5MzE2Mzg0MzY4OTQ5Mg&filename=&opi=89354086",
        "code_filename": "downloads/5_AI_Operations_Dashboard_code.html"
    },
    {
        "id": "a442cf26ca864fc99f115779bb3d03ba",
        "title": "Agent Operations & Orchestration",
        "screenshot_url": "https://lh3.googleusercontent.com/aida/AEtjO1VoKPDmYkYhUxOVANA197N4Z2K4GkYhHgSOc_vkPyA1dh2mCCthctM-C9khV-PDFEPrbYRTROViWEdOZd9oaTz9LAYkKdK5gPnYi8nstMCv9LrMcUNsWP3bTVkjWHWe9zCau_GQP7sa8pMGLbFH8KOkg-xpNAsvhYML_rbETY9UXsSCBfORgZ5dARHR30NKjo-woRGT3NUo0pgmVxAXp8dpHrqry10VNSqrcmla_52vRtTf_bWF--jj1ck",
        "screenshot_filename": "downloads/6_Agent_Operations_Orchestration_screenshot.png",
        "code_url": "https://contribution.usercontent.google.com/download?c=CgthaWRhX2NvZGVmeBJ8Eh1hcHBfY29tcGFuaW9uX2dlbmVyYXRlZF9maWxlcxpbCiVodG1sXzAwMDY1YWEyM2ZiMDZiZTgwNTc2MzI0YjVkMTkxYjQ0EgsSBxDKtuev8hIYAZIBJAoKcHJvamVjdF9pZBIWQhQxNDUyNDg5MzE2Mzg0MzY4OTQ5Mg&filename=&opi=89354086",
        "code_filename": "downloads/6_Agent_Operations_Orchestration_code.html"
    },
    {
        "id": "93f107ab62e742c88386551b520ebab0",
        "title": "Tickets Management Queue",
        "screenshot_url": "https://lh3.googleusercontent.com/aida/AEtjO1UyFmJZp5tCcX1bzy3lUIe61CpG6BWXrvsHwqUnEIxpfyJSTx2JPv_kOu1z8SgZjsfHpkTp7y0ddfUwX6EMTKb6HgLR9m7G7PudMCHaJ1P7YovPbfAhBSDxy_9UWJY3MZEQ0nt1B0v1DwRAmfRbJ4ujqcWrWmmhkzFLXesPJlEi9VDaqLV5x0pLboQgwTglsvzWM48gK9NrTTHNa_NKFV1xZFmt4nHUcwtwHV6IusAgwqhRRj2Edu2g23Vh",
        "screenshot_filename": "downloads/7_Tickets_Management_Queue_screenshot.png",
        "code_url": "https://contribution.usercontent.google.com/download?c=CgthaWRhX2NvZGVmeBJ8Eh1hcHBfY29tcGFuaW9uX2dlbmVyYXRlZF9maWxlcxpbCiVodG1sXzAwMDY1YWEyM2ZkMDE1MjUwODlhZjYxZmY4MGE2N2QxEgsSBxDKtuev8hIYAZIBJAoKcHJvamVjdF9pZBIWQhQxNDUyNDg5MzE2Mzg0MzY4OTQ5Mg&filename=&opi=89354086",
        "code_filename": "downloads/7_Tickets_Management_Queue_code.html"
    },
    {
        "id": "54795398a5f74ce4a05e17907fc1c312",
        "title": "AI Resolution History & Audit Trails",
        "screenshot_url": "https://lh3.googleusercontent.com/aida/AEtjO1VxceGvpceHhIPEu3Tcni2WGRU0_wI1C1BGBuBuctshT8U57KwcgjMKwNIizUaVoh6VWcS_qk2ZwmMdhzA1oEXdkeXwASUz8sHj6pjihMCfUmUxDpOPpJYvYHEczpKmosWfG5wNlKe7C8uU_HjEXc8xfjwdG3MS3vezMMP7IRgru5W1c15rOT1nMLSgHgbWvtiVxhQOCBMLAVbTMlzjCudubq0j6si4NuXf_f1eDfseyvvBLTif9x8f71Ue",
        "screenshot_filename": "downloads/8_AI_Resolution_History_Audit_Trails_screenshot.png",
        "code_url": "https://contribution.usercontent.google.com/download?c=CgthaWRhX2NvZGVmeBJ8Eh1hcHBfY29tcGFuaW9uX2dlbmVyYXRlZF9maWxlcxpbCiVodG1sXzAwMDY1YWEyM2ZiZmQyN2UwNTIyYTEwODg3MDJkNzdmEgsSBxDKtuev8hIYAZIBJAoKcHJvamVjdF9pZBIWQhQxNDUyNDg5MzE2Mzg0MzY4OTQ5Mg&filename=&opi=89354086",
        "code_filename": "downloads/8_AI_Resolution_History_Audit_Trails_code.html"
    },
    {
        "id": "4239f555ddb34d81888da2a41a3852b9",
        "title": "Notification Center & Real-Time Alerts",
        "screenshot_url": "https://lh3.googleusercontent.com/aida/AEtjO1X5O1HaQ3pZAHjPEVadkIj9kfeaVjLfhtTkXvmZq1TZBZ8p7-VaK5T-0rN2fmO6yjmhLXaA68x0Z5i8mNCfTKKOtoAKhoXHFC7rMUhUv4Ad6shoxZqOS0mJyYKWqIFcvbwbe7nBrH2O0LJN7osHAUHVrwKaMNwSg_NYQe6FYOG1dK4FJsZdoJ_nl79vwX9D_ocDvJQJwS__HHgWyD4G3dW68iwbl0D5VuibbSTLZ2xBhkaaKOJken-0Be_g",
        "screenshot_filename": "downloads/9_Notification_Center_Real_Time_Alerts_screenshot.png",
        "code_url": "https://contribution.usercontent.google.com/download?c=CgthaWRhX2NvZGVmeBJ8Eh1hcHBfY29tcGFuaW9uX2dlbmVyYXRlZF9maWxlcxpbCiVodG1sXzAwMDY1YWEyNjQwZWYyNDQwOTI1ZDExZDJlMjAwOTEyEgsSBxDKtuev8hIYAZIBJAoKcHJvamVjdF9pZBIWQhQxNDUyNDg5MzE2Mzg0MzY4OTQ5Mg&filename=&opi=89354086",
        "code_filename": "downloads/9_Notification_Center_Real_Time_Alerts_code.html"
    },
    {
        "id": "05c519ccb3c64b86b673aa2f7eb63271",
        "title": "Raise Incident & Ingestion Portal",
        "screenshot_url": "https://lh3.googleusercontent.com/aida/AEtjO1XbIbfwIh9JfwW4ix9PmT5hTO_vMvPb1r5KivW4L8awoBEKvgr-HPw2lajD22jsT1gLvKr07GEa1W4CgOPlC9ZGfZM3oVPhH2yXoj612SXSgHt5T9-P1Il-pqb75fUjXzoqfQ5VCJOG6218Ehw8TRDNbo3TCxKKzQOL5OO2_9d1x1TayMGXGSJdKK1NiRml702-HrDU5eH0P734RJAlmhjf8I6bfJvwTonDmw5mJ0pe6mqWDMVlp9Twtefb",
        "screenshot_filename": "downloads/10_Raise_Incident_Ingestion_Portal_screenshot.png",
        "code_url": "https://contribution.usercontent.google.com/download?c=CgthaWRhX2NvZGVmeBJ8Eh1hcHBfY29tcGFuaW9uX2dlbmVyYXRlZF9maWxlcxpbCiVodG1sXzAwMDY1YWEyNjNmZjBhMjgwMzgzOGY3ZmY2MzJiMTZmEgsSBxDKtuev8hIYAZIBJAoKcHJvamVjdF9pZBIWQhQxNDUyNDg5MzE2Mzg0MzY4OTQ5Mg&filename=&opi=89354086",
        "code_filename": "downloads/10_Raise_Incident_Ingestion_Portal_code.html"
    }
]

headers = {'User-Agent': 'Mozilla/5.0'}

for item in items:
    if "screenshot_url" in item:
        url = item["screenshot_url"]
        path = item["screenshot_filename"]
        print(f"Downloading screenshot for {item['title']} -> {path}")
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req) as resp, open(path, 'wb') as out:
            out.write(resp.read())

    if "code_url" in item:
        url = item["code_url"]
        path = item["code_filename"]
        print(f"Downloading code for {item['title']} -> {path}")
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req) as resp, open(path, 'wb') as out:
            out.write(resp.read())

print("All downloads completed successfully.")
