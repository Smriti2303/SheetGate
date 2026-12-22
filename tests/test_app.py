import os,tempfile,unittest,io
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from app import app,validate
class TestSheetGate(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();os.environ['APP_DATA_DIR']=self.tmp.name;self.c=TestClient(app)
  self.d=self.c.get('/api/demo').json()
 def tearDown(self):self.tmp.cleanup();os.environ.pop('APP_DATA_DIR',None)
 def run_demo(self):return self.c.post('/api/validate',json=self.d)
 def test_demo_reconciliation(self):
  r=self.run_demo();self.assertEqual(r.status_code,200);x=r.json();self.assertEqual(x['accepted']+x['rejected'],x['total']);self.assertEqual(x['rejected'],7);self.assertTrue(x['totals']['balanced']);self.assertEqual(x['trimmed_cells'],1);self.assertFalse(x['ready'])
 def test_duplicates(self):
  x=self.run_demo().json();self.assertEqual(x['counts']['unique'],2)
 def test_export_history(self):
  x=self.run_demo().json();rid=x['id'];self.assertEqual(self.c.get('/api/history').json()[0]['id'],rid);b=self.c.get(f'/api/runs/{rid}/xlsx').content;w=load_workbook(io.BytesIO(b));self.assertEqual(w.sheetnames,['Accepted','Rejected','Errors']);self.assertEqual(w['Rejected'].max_row,8)
 def test_upload_csv(self):
  r=self.c.post('/api/upload',files={'file':('a.csv',b'ID,Amount\na,1\nb,2','text/csv')});self.assertEqual(r.status_code,200);self.assertEqual(len(r.json()['rows']),2)
 def test_duplicate_header(self):self.assertEqual(self.c.post('/api/upload',files={'file':('a.csv',b'a,a\n1,2')}).status_code,400)
 def test_formula_and_schema(self):
  x=validate({'headers':['A'],'rows':[{'A':'=1+1'}]},[],['A','B'],'',True);self.assertEqual(x['rejected'],1);self.assertEqual(x['schema']['missing'],['B']);self.assertFalse(x['ready'])
 def test_bad_rule(self):
  d=self.d;d['rules']=[{'column':'No','kind':'number'}];self.assertEqual(self.c.post('/api/validate',json=d).status_code,400)
 def test_origin_rejected(self):self.assertEqual(self.c.post('/api/validate',headers={'Origin':'https://evil.example'},json=self.d).status_code,403)
if __name__=='__main__':unittest.main()
