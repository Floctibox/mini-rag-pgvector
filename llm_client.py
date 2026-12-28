from dotenv import load_dotenv
from groq import Groq
from google import genai
import time
MODELE_GEMINI = "gemini-3.5-flash-lite"
MODELE_GROQ = "openai/gpt-oss-20b"
load_dotenv()
client_gemini = genai.Client()
client_groq = Groq()

PRIX = {
    MODELE_GEMINI: (0.30, 2.50),
    MODELE_GROQ: (0.17, 0.36),
}
def cout(modele:str,tokens_in:int,tokens_out:int)->float:
    if modele not in PRIX:
        raise ValueError(f"pas de modele présent : {modele}")
    res = PRIX[modele][0] * tokens_in / 1000000
    res += PRIX[modele][1] * tokens_out / 1000000
    return res


class LLMClient:
    def __init__(self,modele):
        if modele not in PRIX:
            raise ValueError(f"le modele n'est pas présent : {modele}")
        self.modele = modele
    def _groq(self,prompt,system,temperature):
        messages_groq = []
        if(system is not None):
            messages_groq.append({"role":"system","content":system})
        messages_groq.append({"role":"user",
                    "content":prompt,})
        message=client_groq.chat.completions.create(
            messages=messages_groq,
            model=self.modele,
            temperature=temperature,
            max_completion_tokens=4096,  # réflexion comprise : à 2048, certaines réponses étaient vides
        )
        return message.choices[0].message.content, message.usage.prompt_tokens, message.usage.completion_tokens
    def _gemini(self,prompt,system,temperature):
        interaction = client_gemini.interactions.create(
            model=self.modele,
            input=prompt,
            generation_config={
                "temperature":temperature
            },
            system_instruction=system,
        )
        return interaction.output_text, interaction.usage.total_input_tokens, interaction.usage.total_output_tokens + (interaction.usage.total_thought_tokens or 0)
    def appeler(self,prompt,system=None,temperature=0.7):
        start = time.perf_counter()
        if self.modele == MODELE_GEMINI:
            texte,token_in,token_out = self._gemini(prompt,system,temperature)
        else:
            texte,token_in,token_out = self._groq(prompt,system,temperature)        
        fin = time.perf_counter() - start
        prix = cout(self.modele,token_in,token_out)
        return {"modele":self.modele,"texte":texte,"tokens_in":token_in,"tokens_out":token_out,"latence_s":fin,"cout_usd":prix}
