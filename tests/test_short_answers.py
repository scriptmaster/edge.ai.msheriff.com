import json
import unittest
from model import arithmetic_answer, format_reply, ModelError

class ShortAnswersTest(unittest.TestCase):
 def test_short_answers_have_complete_second_sentence(self):
  for question,answer in [('What is 1+2?','3'),('Capital of Colombia?','Bogotá'),('Capital of Brazil?','Brasília'),('Capital of São Tomé and Príncipe?','São Tomé'),('Capital of India?','New Delhi')]:
   with self.subTest(answer=answer):
    result=format_reply({'paragraphs':[answer]},question)
    self.assertEqual(result['paragraphs'][0],answer)
    self.assertEqual(len(result['paragraphs']),2)
    self.assertTrue(result['paragraphs'][1].endswith('.'))
    self.assertIn(answer,result['paragraphs'][1])
    self.assertEqual(json.loads(json.dumps(result,ensure_ascii=False)),result)
 def test_fragment_second_paragraph_is_replaced(self):
  self.assertEqual(format_reply({'paragraphs':['Paris','France']},'What is the capital of France?')['paragraphs'][1],'For your question “What is the capital of France?”, the answer is Paris.')
 def test_long_answer_is_preserved(self):
  result={'paragraphs':['This is a longer explanation that needs more than a dozen words to describe the requested topic clearly and accurately.']}
  self.assertEqual(format_reply(result,'Explain this.'),result)
 def test_long_question_stays_inside_response_limit(self):
  result=format_reply({'paragraphs':['Bogotá']},'x'*2000)
  self.assertLessEqual(len(result['paragraphs'][1]),450)
 def test_arithmetic(self):
  for expression,expected in [('What is 1+2?','3'),('2+2','4'),('12-5','7'),('7*8','56'),('20/4','5'),('0.1+0.2','0.3'),('-3 × 4','-12'),('Compute 9 ÷ 2','4.5'),('5-5','0')]:
   self.assertEqual(arithmetic_answer(expression),expected)
  for text in ['Capital of France?','Explain 1+2 in detail','__import__("os")','999999999999*2']:
   self.assertIsNone(arithmetic_answer(text))
  with self.assertRaises(ModelError):arithmetic_answer('1/0')

 def test_capital_sentence_is_presented_as_short_answer_plus_sentence(self):
  for city,country in [('Paris','France'),('Bogotá','Colombia'),('Brasília','Brazil'),('São Tomé','São Tomé and Príncipe')]:
   sentence=f'The capital of {country} is {city}.'
   result=format_reply({'paragraphs':[sentence]},f'What is the capital of {country}?')
   self.assertEqual(result['paragraphs'],[city,f'For your question “What is the capital of {country}?”, the answer is {city}.'])

 def test_verbose_capital_apposition_does_not_become_first_paragraph(self):
  result=format_reply({'paragraphs':['The capital of Brazil is Brasília, a planned city. It has many landmarks.']},'What is the capital of Brazil?')
  self.assertEqual(result['paragraphs'],['Brasília','For your question “What is the capital of Brazil?”, the answer is Brasília.'])
