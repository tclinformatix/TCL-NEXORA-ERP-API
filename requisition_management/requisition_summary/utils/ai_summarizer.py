from openai import OpenAI

class AISummarizer:

    def __init__(self,request):
        self.request = request
        self.openai = OpenAI(base_url='http://localhost:11434/v1', api_key='ollama')

    def test_message(self):
        message = "Hello, Llama! This is my first ever message to you! Hi!"
        response = self.openai.chat.completions.create(model="llama3.2", messages=[{"role":"user", "content":message}])
        result = response.choices[0].message.content
        return {'result':result}

    