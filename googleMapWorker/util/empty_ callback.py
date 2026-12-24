import json
import requests
from async_task import host

def callback_empty(task_id):
    payload = {
        "task_id": task_id,
        "status": "empty"
    }
    headers = {
        "Content-Type": "application/json"
    }
    url = "http://{}:5555/hsocde/task/notify".format(host)
    response = requests.post(url, data=json.dumps(payload), headers=headers)
    print(response)