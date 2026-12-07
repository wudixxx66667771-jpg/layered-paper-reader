import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from pdf_layers import norm,locate,fitz,validate_coverage,validate_critique_review,format_questions
class TestAnchors(unittest.TestCase):
    def test_exact_and_whitespace(self):
        data=[(c,fitz.Rect(i,0,i+1,1),0) for i,c in enumerate('主张ABC')]
        self.assertEqual(len(locate(data,'主 张ＡＢＣ')),1)
        with self.assertRaises(ValueError):locate(data,'主張ABC')
    def test_ambiguous(self):
        data=[(c,fitz.Rect(i,0,i+1,1),0) for i,c in enumerate('主张主张')]
        with self.assertRaises(ValueError):locate(data,'主张')
        self.assertEqual(locate(data,'主张',2)[0].x0,2)
    def test_private_noise(self): self.assertEqual(norm('一\ue5d2 二'),'一二')
class TestCoverage(unittest.TestCase):
    def test_missing_page(self):
        with self.assertRaises(ValueError): validate_coverage({'scope':'full','page_review':[]},2)
    def test_zero_marks_requires_reason(self):
        page={'page':1,'status':'read_and_reviewed','scope':'正文','marks':0}
        with self.assertRaises(ValueError): validate_coverage({'page_review':[page],'marks':[]},1)
        page['no_marks_reason']='纯参考文献页'
        validate_coverage({'page_review':[page],'marks':[]},1)
    def test_count_mismatch(self):
        with self.assertRaises(ValueError): validate_coverage({'page_review':[{'page':1,'status':'read_and_reviewed','scope':'正文','marks':1}],'marks':[]},1)
    def test_sample(self): validate_coverage({'scope':'sample','coverage':'第2页节选'},14)
class TestCritiqueReview(unittest.TestCase):
    def setUp(self):
        self.plan={'marks':[{'id':'C','role':'claim'},{'id':'R1','role':'reason','targets':['C']},{'id':'R2','role':'reason','targets':['C']},{'id':'Q','role':'critique','question':'为什么该理由支持结论？','note':'Specific analytical gap.'}], 'critique_review':[{'id':'Q','claims':['C'],'branches':[{'ids':['R1'],'chain':'first chain'},{'ids':['R2'],'chain':'second chain'}],'selection':'only one needs criticism','disposition':'keep'}]}
    def test_full_chains(self): validate_critique_review(self.plan)
    def test_missing_sibling_reason(self):
        self.plan['critique_review'][0]['branches'].pop()
        with self.assertRaises(ValueError): validate_critique_review(self.plan)
    def test_missing_review(self):
        self.plan.pop('critique_review')
        with self.assertRaises(ValueError): validate_critique_review(self.plan)
    def test_missing_question(self):
        self.plan['marks'][-1].pop('question')
        with self.assertRaises(ValueError): validate_critique_review(self.plan)
    def test_invalid_question(self):
        for bad in ('', '问题', '？', '第一行\n第二行？'):
            self.plan['marks'][-1]['question']=bad
            with self.assertRaises(ValueError): validate_critique_review(self.plan)
    def test_missing_analysis(self):
        self.plan['marks'][-1]['note']=' '
        with self.assertRaises(ValueError): validate_critique_review(self.plan)
    def test_multiple_confirmed_questions(self):
        qs=['为什么制度尚不成熟，就可以降低明确性要求？', '事项规模较小，究竟意味着更容易做到明确，还是意味着在法律上应当更加明确？']
        self.plan['marks'][-1]['question']=qs.copy()
        self.plan['approved_questions']={'Q':qs.copy()}
        validate_critique_review(self.plan)
        self.assertEqual(format_questions(qs),'问题一：'+qs[0]+'\n问题二：'+qs[1])
        for changed in ([qs[1],qs[0]], [qs[0]], ['是否合理？']):
            self.plan['marks'][-1]['question']=changed
            with self.assertRaises(ValueError): validate_critique_review(self.plan)
    def test_locked_critique_deletion(self):
        self.plan['approved_questions']={'Q':[self.plan['marks'][-1]['question']]}
        self.plan['marks'].pop(); self.plan['critique_review']=[]
        with self.assertRaises(ValueError): validate_critique_review(self.plan)
    def test_invalid_question_list(self):
        for bad in ([], ['有效问题？','无问号'], ['有效问题？',None]):
            self.plan['marks'][-1]['question']=bad
            with self.assertRaises(ValueError): validate_critique_review(self.plan)
    def test_no_critique(self): validate_critique_review({'marks':[{'id':'C','role':'claim'}]})
if __name__=='__main__':unittest.main()
