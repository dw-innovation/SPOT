"""Predictions from the fine-tuned models on Hugging Face endpoints (HF_LLAMA_ENDPOINT_*).
For the model production uses through the LLM hub, see run_hub_predictions.py."""
import pandas as pd
import requests
import os
import jsonlines
from dotenv import load_dotenv
from argparse import ArgumentParser
from tqdm import tqdm

load_dotenv()
HF_LLAMA_ENDPOINT_PROD = os.getenv("HF_LLAMA_ENDPOINT_PROD")
HF_LLAMA_ENDPOINT_DEV = os.getenv("HF_LLAMA_ENDPOINT_DEV")
HF_ACCESS_TOKEN = os.getenv("HF_ACCESS_TOKEN")
HF_MAX_NEW_TOKEN = os.getenv("HF_MAX_NEW_TOKEN", 1048)
HF_TOP_P = os.getenv("HF_TOP_P", 0.1)
HF_TEMPERATURE = os.getenv("HF_TEMPERATURE", 0.001)
PROMPT_FILE_DEV = os.getenv("PROMPT_FILE_DEV")
PROMPT_FILE_PROD = os.getenv("PROMPT_FILE_PROD")


def load_prompt(environment):
    """The prompt for the environment: PROMPT_FILE_DEV for "development", else PROMPT_FILE_PROD.
    (The production prompt used to be an undefined name, so a production run stopped with a
    NameError, and the module could not be imported without PROMPT_FILE_DEV.)"""
    path = PROMPT_FILE_DEV if environment == "development" else PROMPT_FILE_PROD
    if not path:
        raise RuntimeError(f'set {"PROMPT_FILE_DEV" if environment == "development" else "PROMPT_FILE_PROD"}')
    with open(path, 'r') as file:
        return file.read()

# {"sentence": "", "model_result": ""}

headers = {
    "Accept": "application/json",
    "Authorization": f'Bearer {HF_ACCESS_TOKEN}',
    "Content-Type": "application/json"
}

def query(payload, environment):
    endpoint = HF_LLAMA_ENDPOINT_DEV if environment == "development" else HF_LLAMA_ENDPOINT_PROD
    print(f'Environment is {environment}')
    response = requests.post(endpoint, headers=headers, json=payload)
    # response = response.json()
    return response
    # return response[0]['generated_text']


if __name__ == '__main__':
    output_file = 'benchmarking/results/spot_Mistral-Small-24B-Base-2501-unsloth_ep10_training_ds_v16_3-17_1_2-18_3_param-4_prompt-v2-descriptor_updates_02022026_remote.jsonl'
    benchmarking_file = 'benchmarking/data/goldstandard_testing_dataset.xlsx'
    gold_sheet_name = 'descriptor_updates_02022026'
    environment = "development"

    prompt = load_prompt(environment)
    gold_ds = pd.read_excel(benchmarking_file, sheet_name=gold_sheet_name)
    gold_ds = gold_ds.to_dict(orient='records')

    responses = []
    for item in tqdm(gold_ds, total=len(gold_ds)):
        sentence = item['sentence']
        response = query({
            "inputs": sentence.lower(),
            "prompt": prompt,
            "max_new_tokens": HF_MAX_NEW_TOKEN,
            "top_p": HF_TOP_P,
            "temperature": HF_TEMPERATURE
        }, environment)
        raw_output = response.json()[0]['generated_text']
        responses.append({
            'sentence': sentence,
            'model_result': raw_output
        })

    with jsonlines.open(output_file, mode='w') as writer:
        for sample in responses:
            writer.write(sample)
