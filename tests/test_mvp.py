import json
import os
from zipfile import ZipFile
from xml.etree import ElementTree
from io import BytesIO
import unittest
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
from datetime import date
from types import SimpleNamespace
from pathlib import Path
from bson import ObjectId
os.environ['MONGODB_URI'] = ''
import app as dashboard


class MvpLogicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = json.loads(Path('import_data/november_18_2026_roster.json').read_text())
        cls.ids = {row['key']: ObjectId() for row in data['members']}
        cls.templates = []
        for row in data['members']:
            cls.templates.append({
                '_id': ObjectId(), 'memberId': cls.ids[row['key']], 'name': row['name'],
                'juz': row['juz'], 'sourceRow': row['sourceRow'], **row['range']
            })
        cls.active_ids = set(cls.ids.values())

    def test_rotation_and_wrap(self):
        self.assertEqual(dashboard.rotate_juz(3, 4), 7)
        self.assertEqual(dashboard.rotate_juz(30, 1), 1)

    def test_november_22_plan_keeps_26_people_25_slots_and_shared_juz(self):
        plan, warnings = dashboard.build_generation_plan(self.templates, self.active_ids, date(2026, 11, 22))
        self.assertEqual(len(plan), 26)
        self.assertEqual(len({item['slotNumber'] for item in plan}), 25)
        junaid = next(item for item in plan if item['memberId'] == self.ids['junaid'])
        self.assertEqual(junaid['juz'], 7)
        shamel = next(item for item in plan if item['memberId'] == self.ids['dr-shamel-abd-allah'])
        moiz = next(item for item in plan if item['memberId'] == self.ids['mohammed-abdul-moiz'])
        self.assertEqual(shamel['slotNumber'], moiz['slotNumber'])
        self.assertEqual(shamel['juz'], moiz['juz'])
        self.assertTrue(any('Juz 10 needs 2 separate reading portion(s)' in warning for warning in warnings))
        self.assertEqual(shamel['templateStatus'], 'missing')
        self.assertEqual(moiz['templateStatus'], 'missing')



    def test_portion_aware_plan_handles_different_member_and_portion_counts(self):
        from import_juz_templates import build_docs
        source = json.loads(Path('import_data/juz_reading_templates.json').read_text())
        parents, portions = build_docs(source, dashboard.SURAH_NAMES,
            [{'importKey': row['key'], '_id': self.ids[row['key']]} for row in json.loads(Path('import_data/november_18_2026_roster.json').read_text())['members']],
            self.templates)
        parent_docs = [{**p, '_id': ObjectId()} for p in parents]
        # Stable IDs stand in for the IDs inserted by the additive migration.
        portion_docs=[]
        for p in portions:
            portion_docs.append({**p, '_id': ObjectId()})
        plan,warnings=dashboard.build_portioned_generation_plan(self.templates,self.active_ids,date(2026,11,26),parent_docs,portion_docs)
        self.assertEqual((len(plan),len({p['slotNumber'] for p in plan})),(26,25))
        self.assertFalse(any('Juz 14 is assigned to 2 members' in warning for warning in warnings))
        zuh=find_member(plan,self.ids['zuhairabuhisham'])
        self.assertEqual(zuh['juz'],6); self.assertEqual(len(zuh['readingPortionIds']),2)
        # A duplicate Juz can share its one verified complete range.
        shamel14=find_member(plan,self.ids['dr-shamel-abd-allah'])
        moiz14=find_member(plan,self.ids['mohammed-abdul-moiz'])
        self.assertEqual((shamel14['juz'],moiz14['juz']),(14,14))
        self.assertEqual(shamel14['readingPortionIds'],moiz14['readingPortionIds'])
        test_plan,test_warnings=dashboard.build_portioned_generation_plan(
            self.templates,self.active_ids,date(2026,11,28),parent_docs,portion_docs)
        self.assertEqual((len(test_plan),len({p['slotNumber'] for p in test_plan})),(26,25))
        self.assertEqual(test_warnings,[])
        shamel=find_member(test_plan,self.ids['dr-shamel-abd-allah'])
        moiz=find_member(test_plan,self.ids['mohammed-abdul-moiz'])
        self.assertEqual(shamel['juz'],16); self.assertEqual(moiz['juz'],16)
        self.assertEqual(shamel['readingPortionIds'],moiz['readingPortionIds'])
        shared_range=next(p for p in portion_docs if p['_id']==shamel['readingPortionIds'][0])
        self.assertEqual((shared_range['startSurah'],shared_range['startAyah'],shared_range['endSurah'],shared_range['endAyah']),(18,75,20,135))
        self.assertEqual(len(parents),30); self.assertEqual(len(portions),31)

    def test_november_29_shared_pair_uses_verified_complete_juz17(self):
        from import_juz_templates import build_docs
        source=json.loads(Path('import_data/juz_reading_templates.json').read_text())
        members=[{'importKey':row['key'],'_id':self.ids[row['key']]}
                 for row in json.loads(Path('import_data/november_18_2026_roster.json').read_text())['members']]
        parent_docs,portion_docs=build_docs(source,dashboard.SURAH_NAMES,members,self.templates)
        parent_docs=[{**p,'_id':ObjectId()} for p in parent_docs]
        portion_docs=[{**p,'_id':ObjectId()} for p in portion_docs]

        plan,warnings=dashboard.build_portioned_generation_plan(
            self.templates,self.active_ids,date(2026,11,29),parent_docs,portion_docs)

        self.assertEqual(len(plan),26)
        self.assertEqual(len({item['slotNumber'] for item in plan}),25)
        self.assertEqual(warnings,[])
        shamel=find_member(plan,self.ids['dr-shamel-abd-allah'])
        moiz=find_member(plan,self.ids['mohammed-abdul-moiz'])
        self.assertEqual((shamel['juz'],moiz['juz']),(17,17))
        self.assertEqual(shamel['slotNumber'],moiz['slotNumber'])
        self.assertEqual(shamel['readingPortionIds'],moiz['readingPortionIds'])
        portion=next(p for p in portion_docs if p['_id']==shamel['readingPortionIds'][0])
        self.assertEqual((portion['startSurah'],portion['startAyah'],portion['endSurah'],portion['endAyah']),
                         (21,1,22,78))

    def test_november_30_plan_shares_verified_juz18_for_26_members(self):
        from import_juz_templates import build_docs
        source=json.loads(Path('import_data/juz_reading_templates.json').read_text())
        members=[{'importKey':row['key'],'_id':self.ids[row['key']]}
                 for row in json.loads(Path('import_data/november_18_2026_roster.json').read_text())['members']]
        parents,portions=build_docs(source,dashboard.SURAH_NAMES,members,self.templates)
        parents=[{**p,'_id':ObjectId()} for p in parents]
        portions=[{**p,'_id':ObjectId()} for p in portions]
        plan,warnings=dashboard.build_portioned_generation_plan(
            self.templates,self.active_ids,date(2026,11,30),parents,portions)
        self.assertEqual((len(plan),len({p['slotNumber'] for p in plan})),(26,25))
        self.assertEqual(warnings,[])
        shamel=find_member(plan,self.ids['dr-shamel-abd-allah'])
        moiz=find_member(plan,self.ids['mohammed-abdul-moiz'])
        self.assertEqual((shamel['juz'],moiz['juz']),(18,18))
        self.assertEqual(shamel['readingPortionIds'],moiz['readingPortionIds'])
        portion=next(p for p in portions if p['_id']==shamel['readingPortionIds'][0])
        self.assertEqual((portion['startSurah'],portion['startAyah'],portion['endSurah'],portion['endAyah']),
                         (23,1,25,20))

    def test_shared_juz_counts_once_in_status_statistics(self):
        day=dashboard.parse_day('2026-11-30')
        items=[{'date':day,'juz':18,'status':'completed'},
               {'date':day,'juz':18,'status':'completed'},
               {'date':day,'juz':19,'status':'pending'}]
        self.assertEqual(dashboard.count_status_juz(items,'completed'),1)
        self.assertEqual(dashboard.count_status_juz(items,'pending'),1)

    def test_follow_up_list_deduplicates_members_and_drops_resolved_missed_dates(self):
        first_id,second_id=self.ids['junaid'],self.ids['kotaiba']
        rows=[
            {'_id':ObjectId(),'memberId':first_id,'date':dashboard.parse_day('2026-11-28'),'juz':17,'status':'overdue'},
            {'_id':ObjectId(),'memberId':first_id,'date':dashboard.parse_day('2026-11-28'),'juz':18,'status':'overdue'},
            {'_id':ObjectId(),'memberId':first_id,'date':dashboard.parse_day('2026-11-27'),'juz':16,'status':'overdue'},
            {'_id':ObjectId(),'memberId':second_id,'date':dashboard.parse_day('2026-11-28'),'juz':19,'status':'overdue'},
        ]
        class Cursor(list):
            def sort(self,key,direction=1): return Cursor(sorted(self,key=lambda row:row.get(key),reverse=direction<0))
        class FakeAssignments:
            def find(self,query): return Cursor([row for row in rows if row.get('status')==query['status']])
        class FakeMembers:
            def find_one(self,query): return {'_id':query['_id'],'name':{first_id:'Junaid',second_id:'Kotaiba'}[query['_id']]}
        client=dashboard.app.test_client()
        with client.session_transaction() as session: session['authenticated']=True
        with patch.object(dashboard,'mongo_ready',return_value=True),patch.object(dashboard,'assignments',FakeAssignments()),patch.object(dashboard,'members',FakeMembers()):
            first=client.get('/api/follow-up').get_json()['members']
            for row in rows:
                if row['memberId']==first_id: row['status']='completed_late'
            second=client.get('/api/follow-up').get_json()['members']
        junaid=next(row for row in first if row['memberName']=='Junaid')
        self.assertEqual(junaid['missedDates'],['2026-11-27','2026-11-28'])
        self.assertEqual(len(first),2)
        self.assertEqual(len(second),1)
        self.assertEqual(second[0]['memberName'],'Kotaiba')
        self.assertEqual(second[0]['missedDates'],['2026-11-28'])
        self.assertEqual(len(second[0]['missedReadings']),1)

    def test_dashboard_api_counts_shared_juz_once(self):
        day=dashboard.parse_day('2026-11-30')
        rows=[
            {'_id':ObjectId(),'memberId':self.ids['dr-shamel-abd-allah'],'date':day,'juz':18,'status':'completed','slotNumber':15,'createdAt':datetime(2026,11,30,tzinfo=timezone.utc)},
            {'_id':ObjectId(),'memberId':self.ids['mohammed-abdul-moiz'],'date':day,'juz':18,'status':'completed','slotNumber':15,'createdAt':datetime(2026,11,30,tzinfo=timezone.utc)},
            {'_id':ObjectId(),'memberId':self.ids['junaid'],'date':day,'juz':19,'status':'pending','slotNumber':16,'createdAt':datetime(2026,11,30,tzinfo=timezone.utc)},
        ]
        names={self.ids['dr-shamel-abd-allah']:'Dr. Shamel Abd-Allah',
               self.ids['mohammed-abdul-moiz']:'Mohammed Abdul Moiz',self.ids['junaid']:'Junaid'}
        class Cursor(list):
            def sort(self,key,direction=1): return Cursor(sorted(self,key=lambda row:row.get(key),reverse=direction<0))
        class FakeAssignments:
            def find(self,query): return Cursor([row.copy() for row in rows if row['date']==query['date']])
        class FakeMembers:
            def count_documents(self,query): return 3
            def find_one(self,query): return {'_id':query['_id'],'name':names[query['_id']]}
        client=dashboard.app.test_client()
        with client.session_transaction() as session: session['authenticated']=True
        with patch.object(dashboard,'mongo_ready',return_value=True),patch.object(dashboard,'assignments',FakeAssignments()),patch.object(dashboard,'members',FakeMembers()):
            result=client.get('/api/dashboard?date=2026-11-30').get_json()
        self.assertEqual(result['assignedMembers'],3)
        self.assertEqual(result['assignmentSlots'],2)
        self.assertEqual(result['completed'],1)
        self.assertEqual(result['pending'],1)


    def test_deadline_uses_local_ten_am_and_late_completion_keeps_original_date(self):
        assignment={'date':dashboard.parse_day('2026-11-26')}
        deadline=dashboard.assignment_deadline(assignment)
        self.assertEqual(deadline.isoformat(),'2026-11-27T18:00:00+00:00')
        before=dashboard.completion_change_for_assignment('completed',assignment,deadline-timedelta(seconds=1))
        after=dashboard.completion_change_for_assignment('completed',assignment,deadline)
        overdue=dashboard.completion_change_for_assignment('pending',assignment,deadline)
        self.assertEqual(before['status'],'completed')
        self.assertEqual(after['status'],'completed_late')
        self.assertEqual(overdue['status'],'overdue')
        self.assertEqual(assignment['date'].date(),date(2026,11,26))

    def test_daily_review_marks_unreported_assignment_overdue_idempotently(self):
        assignment={'_id':ObjectId(),'memberId':self.ids['junaid'],'date':dashboard.parse_day('2026-11-26'),'status':'pending','juz':11}
        class FakeAssignments:
            def find(self, query): return [dict(assignment)] if query.get('status')==assignment['status'] else []
            def find_one(self, query): return dict(assignment) if query.get('_id')==assignment['_id'] else None
            def update_one(self, query, update):
                if query.get('_id')==assignment['_id'] and (query.get('status') is None or query.get('status')==assignment['status']):
                    assignment.update(update['$set']); return SimpleNamespace(modified_count=1,matched_count=1)
                return SimpleNamespace(modified_count=0,matched_count=0)
        docs={}
        class FakeReminders:
            def find_one(self, query): return docs.get(query.get('assignmentId'))
            def update_one(self, query, update, upsert=False):
                key=query['assignmentId']; inserted=key not in docs
                if inserted and upsert: docs[key]={**update['$setOnInsert'],'_id':ObjectId()}
                return SimpleNamespace(upserted_id=docs[key]['_id'] if inserted and upsert else None)
        class FakeMembers:
            def find_one(self, query): return {'_id':query['_id'],'name':'Junaid'}
        now=datetime(2026,11,27,18,1,tzinfo=timezone.utc)
        with patch.object(dashboard,'assignments',FakeAssignments()),patch.object(dashboard,'reminders',FakeReminders()),patch.object(dashboard,'members',FakeMembers()),patch.object(dashboard,'persist_daily_calendar',return_value={'created':False}):
            first=dashboard.run_daily_review(now); second=dashboard.run_daily_review(now)
        self.assertEqual(assignment['status'],'overdue')
        self.assertEqual(first,{'overdue':1,'reminders':1,'calendarCreated':False})
        self.assertEqual(second,{'overdue':0,'reminders':0,'calendarCreated':False})
        self.assertEqual(len(docs),1)

    def test_nov30_rollover_keeps_nov29_records_and_generates_new_date(self):
        day=dashboard.parse_day('2026-11-29')
        rows=[
            {'_id':ObjectId(),'memberId':self.ids['dr-shamel-abd-allah'],'date':day,'juz':17,'status':'pending','completedAt':None},
            {'_id':ObjectId(),'memberId':self.ids['mohammed-abdul-moiz'],'date':day,'juz':17,'status':'pending','completedAt':None},
        ]
        original_ids={row['_id'] for row in rows}
        class FakeAssignments:
            def find(self,query):
                return [row for row in rows if all(row.get(key)==value for key,value in query.items())]
            def update_one(self,query,update):
                row=next((row for row in rows if row['_id']==query.get('_id') and row.get('status')==query.get('status')),None)
                if row: row.update(update['$set']); return SimpleNamespace(modified_count=1,matched_count=1)
                return SimpleNamespace(modified_count=0,matched_count=0)
        class FakeReminders:
            def find_one(self,query): return {'assignmentId':query['assignmentId']}
            def update_one(self,*args,**kwargs): return SimpleNamespace(upserted_id=None)
        generated=[]
        now=datetime(2026,11,30,18,1,tzinfo=timezone.utc)
        with patch.object(dashboard,'assignments',FakeAssignments()), \
             patch.object(dashboard,'reminders',FakeReminders()), \
             patch.object(dashboard,'persist_daily_calendar',side_effect=lambda target:(generated.append(target) or {'created':True})):
            result=dashboard.run_daily_review(now)
        self.assertEqual(result,{'overdue':2,'reminders':0,'calendarCreated':True})
        self.assertEqual({row['_id'] for row in rows},original_ids)
        self.assertTrue(all(row['date']==day and row['status']=='overdue' for row in rows))
        self.assertEqual(generated,[date(2026,11,30)])

    def test_dashboard_keeps_selected_date_in_refresh_url(self):
        client=dashboard.app.test_client()
        with client.session_transaction() as session: session['authenticated']=True; session['username']='Basem'
        response=client.get('/?date=2026-11-26')
        self.assertEqual(response.status_code,200)
        self.assertIn(b'data-today="2026-11-26"',response.data)

    def test_shared_source_row_counts_as_one_assignment_slot(self):
        assignments = [
            {'_id': ObjectId(), 'sourceRow': '15A'},
            {'_id': ObjectId(), 'sourceRow': '15B'},
            {'_id': ObjectId(), 'sourceRow': '16'},
        ]
        self.assertEqual(len({dashboard.assignment_slot_key(item) for item in assignments}), 2)

    def test_duplicate_date_prevention(self):
        self.assertFalse(dashboard.calendar_already_exists(0, None))
        self.assertTrue(dashboard.calendar_already_exists(1, None))
        self.assertTrue(dashboard.calendar_already_exists(0, {'date': 'exists'}))

    def test_persist_calendar_does_not_duplicate_existing_date(self):
        class ExistingAssignments:
            def count_documents(self,query): return 26
            def insert_many(self,*args,**kwargs): raise AssertionError('Existing calendar must not be rewritten.')
        class ExistingRuns:
            def find_one(self,query): return {'date':query['date']}
        with patch.object(dashboard,'assignments',ExistingAssignments()),patch.object(dashboard,'calendar_runs',ExistingRuns()):
            result=dashboard.persist_daily_calendar(date(2026,11,30))
        self.assertEqual(result,{'created':False})

    def test_completion_status_sets_and_clears_timestamp(self):
        from datetime import datetime, timezone, timedelta
        now = datetime(2026, 11, 22, tzinfo=timezone.utc)
        complete = dashboard.completion_change('completed', 'admin', now)
        self.assertEqual(complete['completedAt'], now)
        self.assertEqual(complete['reportedVia'], 'admin')
        pending = dashboard.completion_change('pending', 'admin', now)
        self.assertIsNone(pending['completedAt'])
        self.assertIsNone(pending['reportedVia'])

    def test_personal_links_only_match_intended_assignment_and_member(self):
        assignment = {'_id': ObjectId(), 'memberId': self.ids['junaid'], 'completionLinkNonce': 'nonce'}
        payload = {'assignmentId': str(assignment['_id']), 'memberId': str(assignment['memberId']), 'nonce': 'nonce'}
        self.assertTrue(dashboard.personal_token_matches(payload, assignment))
        self.assertFalse(dashboard.personal_token_matches({**payload, 'memberId': str(self.ids['kotaiba'])}, assignment))
        self.assertFalse(dashboard.personal_token_matches({**payload, 'nonce': 'wrong'}, assignment))

    def test_public_completion_urls_use_configured_base_and_local_fallback(self):
        old = dashboard.app.config['PUBLIC_BASE_URL']
        try:
            dashboard.app.config['PUBLIC_BASE_URL'] = 'https://quran.example.org/'
            with dashboard.app.test_request_context('/'):
                self.assertEqual(dashboard.public_url('personal_completion', token='safe-token'),
                    'https://quran.example.org/complete/safe-token')
            dashboard.app.config['PUBLIC_BASE_URL'] = ''
            with dashboard.app.test_request_context('/', base_url='http://127.0.0.1:5001'):
                self.assertEqual(dashboard.public_url('personal_completion', token='safe-token'),
                    'http://127.0.0.1:5001/complete/safe-token')
        finally:
            dashboard.app.config['PUBLIC_BASE_URL'] = old

    def test_completion_link_api_generates_one_signed_token_per_assignment(self):
        from itsdangerous import URLSafeSerializer
        first_id, second_id = ObjectId(), ObjectId()
        member_one, member_two = self.ids['junaid'], self.ids['kotaiba']
        items = [
            {'_id': first_id, 'memberId': member_one, 'date': dashboard.parse_day('2026-11-27'), 'juz': 11, 'slotNumber': 1, 'completionLinkNonce': 'n-one'},
            {'_id': second_id, 'memberId': member_two, 'date': dashboard.parse_day('2026-11-27'), 'juz': 12, 'slotNumber': 2, 'completionLinkNonce': 'n-two'},
        ]
        class Cursor(list):
            def sort(self, key, direction=1): return Cursor(sorted(self, key=lambda row: row.get(key), reverse=direction < 0))
        class FakeAssignments:
            def find(self, query): return Cursor(items)
        class FakeMembers:
            def find_one(self, query): return {'_id':query['_id'],'name':'Test member','phone':'+14155550123'}
        client=dashboard.app.test_client()
        with client.session_transaction() as session: session.update(authenticated=True,csrf_token='links-csrf')
        old=dashboard.app.config['PUBLIC_BASE_URL']
        try:
            dashboard.app.config['PUBLIC_BASE_URL']='https://quran.example.org'
            with patch.object(dashboard,'mongo_ready',return_value=True),patch.object(dashboard,'assignments',FakeAssignments()),patch.object(dashboard,'members',FakeMembers()):
                response=client.post('/api/completion-links',json={'date':'2026-11-27'},headers={'X-CSRF-Token':'links-csrf'})
        finally: dashboard.app.config['PUBLIC_BASE_URL']=old
        self.assertEqual(response.status_code,200)
        links=response.get_json()['links']
        self.assertEqual(len(links),2)
        self.assertEqual({link['assignmentId'] for link in links},{str(first_id),str(second_id)})
        self.assertTrue(all(link['phone']=='+14155550123' for link in links))
        self.assertTrue(all(link['link'].startswith('https://quran.example.org/complete/') for link in links))
        serializer=URLSafeSerializer(dashboard.app.config['SECRET_KEY'],salt='quran-dashboard-personal-completion-v1')
        payloads=[serializer.loads(link['link'].rsplit('/',1)[1]) for link in links]
        self.assertEqual({p['assignmentId'] for p in payloads},{str(first_id),str(second_id)})
        self.assertEqual({p['memberId'] for p in payloads},{str(member_one),str(member_two)})
        self.assertEqual({p['nonce'] for p in payloads},{'n-one','n-two'})

    def test_reminder_message_uses_specific_assignment_date(self):
        message = dashboard.build_reminder_message('Junaid', date(2026, 11, 14), 29, 'https://quran.example.org/complete/t')
        self.assertIn('November 14, 2026', message)
        self.assertNotIn('(yesterday)', message)

    def test_whatsapp_cloud_sends_personal_approved_template_and_records_acceptance(self):
        assignment,member,fake_assignments,fake_members,fake_reminders=whatsapp_test_records(self.ids['junaid'])
        assignment['status']='pending'
        saved_base=dashboard.app.config['PUBLIC_BASE_URL']
        dashboard.app.config['PUBLIC_BASE_URL']='https://quran.example.org'
        accepted=SimpleNamespace(status_code=200,json=lambda:{'messages':[{'id':'wamid.accepted-test'}]})
        client=dashboard.app.test_client()
        with client.session_transaction() as session:
            session.update(authenticated=True,csrf_token='whatsapp-csrf')
        env={'WHATSAPP_PHONE_NUMBER_ID':'123456789','WHATSAPP_ACCESS_TOKEN':'test-token-never-log',
             'WHATSAPP_ASSIGNMENT_TEMPLATE_NAME':'quran_reading_assignment',
             'WHATSAPP_OVERDUE_TEMPLATE_NAME':'quran_overdue_followup',
             'WHATSAPP_TEMPLATE_LANGUAGE':'en_US','WHATSAPP_API_VERSION':'v27.0'}
        try:
            with patch.object(dashboard,'mongo_ready',return_value=True), \
                 patch.object(dashboard,'assignments',fake_assignments), \
                 patch.object(dashboard,'members',fake_members), \
                 patch.object(dashboard,'reminders',fake_reminders), \
                 patch.dict(os.environ,env), \
                 patch('app.requests.post',return_value=accepted) as post:
                response=client.post(f"/api/assignments/{assignment['_id']}/whatsapp",json={'messageType':'assignment'},headers={'X-CSRF-Token':'whatsapp-csrf'})
                second=client.post(f"/api/assignments/{assignment['_id']}/whatsapp",json={'messageType':'assignment'},headers={'X-CSRF-Token':'whatsapp-csrf'})
        finally:
            dashboard.app.config['PUBLIC_BASE_URL']=saved_base
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.get_json()['acceptedByWhatsApp'])
        self.assertEqual(second.status_code,200)
        self.assertTrue(second.get_json()['alreadySent'])
        self.assertEqual(post.call_count,1)
        url=post.call_args.args[0]
        body=post.call_args.kwargs['json']
        self.assertEqual(url,'https://graph.facebook.com/v27.0/123456789/messages')
        self.assertEqual(body['to'],'14155550123')
        self.assertEqual(body['recipient_type'],'individual')
        self.assertEqual(body['type'],'template')
        self.assertEqual(body['template']['name'],'quran_reading_assignment')
        params=body['template']['components'][0]['parameters']
        self.assertEqual([(item['parameter_name'],item['text']) for item in params[:3]],[
            ('member_name','Junaid'),('juz_number','18'),('assignment_date','November 29, 2026')])
        self.assertEqual(params[3]['parameter_name'],'completion_link')
        self.assertTrue(params[3]['text'].startswith('https://quran.example.org/complete/'))
        self.assertEqual(fake_reminders.row['assignmentDeliveryStatus'],'sent')
        self.assertEqual(fake_reminders.row['assignmentWhatsAppMessageId'],'wamid.accepted-test')
        self.assertEqual(fake_reminders.row['assignmentSentVia'],'whatsapp_cloud_api')
        self.assertIsNotNone(fake_reminders.row['assignmentSentAt'])
        self.assertEqual(fake_reminders.row['deliveryStatus'],'not_sent')

    def test_whatsapp_api_rejection_does_not_mark_reminder_sent(self):
        assignment,member,fake_assignments,fake_members,fake_reminders=whatsapp_test_records(self.ids['junaid'])
        saved_base=dashboard.app.config['PUBLIC_BASE_URL']
        dashboard.app.config['PUBLIC_BASE_URL']='https://quran.example.org'
        rejected=SimpleNamespace(status_code=400,json=lambda:{'error':{'message':'Template is not approved.'}})
        client=dashboard.app.test_client()
        with client.session_transaction() as session:
            session.update(authenticated=True,csrf_token='whatsapp-fail-csrf')
        env={'WHATSAPP_PHONE_NUMBER_ID':'123456789','WHATSAPP_ACCESS_TOKEN':'test-token-never-log',
             'WHATSAPP_ASSIGNMENT_TEMPLATE_NAME':'quran_reading_assignment',
             'WHATSAPP_OVERDUE_TEMPLATE_NAME':'quran_overdue_followup',
             'WHATSAPP_TEMPLATE_LANGUAGE':'en_US','WHATSAPP_API_VERSION':'v27.0'}
        try:
            with patch.object(dashboard,'mongo_ready',return_value=True), \
                 patch.object(dashboard,'assignments',fake_assignments), \
                 patch.object(dashboard,'members',fake_members), \
                 patch.object(dashboard,'reminders',fake_reminders), \
                 patch.dict(os.environ,env), \
                 patch('app.requests.post',return_value=rejected):
                response=client.post(f"/api/assignments/{assignment['_id']}/whatsapp",json={'messageType':'overdue'},headers={'X-CSRF-Token':'whatsapp-fail-csrf'})
        finally:
            dashboard.app.config['PUBLIC_BASE_URL']=saved_base
        self.assertEqual(response.status_code,502)
        self.assertIn('did not accept',response.get_json()['error'])
        self.assertEqual(fake_reminders.row['deliveryStatus'],'not_sent')
        self.assertIsNone(fake_reminders.row.get('sentAt'))
        self.assertIsNone(fake_reminders.row.get('whatsappMessageId'))

    def test_follow_up_send_rejects_pending_assignment(self):
        assignment,member,fake_assignments,fake_members,fake_reminders=whatsapp_test_records(self.ids['junaid'])
        assignment['status']='pending'
        client=dashboard.app.test_client()
        with client.session_transaction() as session:
            session.update(authenticated=True,csrf_token='whatsapp-only-overdue')
        with patch.object(dashboard,'mongo_ready',return_value=True), \
             patch.object(dashboard,'assignments',fake_assignments), \
             patch.object(dashboard,'members',fake_members), \
             patch.object(dashboard,'reminders',fake_reminders), \
             patch('app.requests.post') as post:
            response=client.post(f"/api/assignments/{assignment['_id']}/whatsapp",json={'messageType':'overdue'},headers={'X-CSRF-Token':'whatsapp-only-overdue'})
        self.assertEqual(response.status_code,409)
        self.assertIn('only available for overdue',response.get_json()['error'])
        post.assert_not_called()

    def test_expired_whatsapp_token_is_clear_and_not_recorded_as_sent(self):
        assignment,member,fake_assignments,fake_members,fake_reminders=whatsapp_test_records(self.ids['junaid'])
        saved_base=dashboard.app.config['PUBLIC_BASE_URL']
        dashboard.app.config['PUBLIC_BASE_URL']='https://quran.example.org'
        expired=SimpleNamespace(status_code=401,json=lambda:{'error':{'code':190,'message':'Error validating access token: Session has expired.'}})
        client=dashboard.app.test_client()
        with client.session_transaction() as session:
            session.update(authenticated=True,csrf_token='whatsapp-expired-token')
        env={'WHATSAPP_PHONE_NUMBER_ID':'123456789','WHATSAPP_ACCESS_TOKEN':'test-token-never-log',
             'WHATSAPP_ASSIGNMENT_TEMPLATE_NAME':'quran_reading_assignment',
             'WHATSAPP_OVERDUE_TEMPLATE_NAME':'quran_overdue_followup'}
        try:
            with patch.object(dashboard,'mongo_ready',return_value=True), \
                 patch.object(dashboard,'assignments',fake_assignments), \
                 patch.object(dashboard,'members',fake_members), \
                 patch.object(dashboard,'reminders',fake_reminders), \
                 patch.dict(os.environ,env), patch('app.requests.post',return_value=expired):
                response=client.post(f"/api/assignments/{assignment['_id']}/whatsapp",json={'messageType':'overdue'},headers={'X-CSRF-Token':'whatsapp-expired-token'})
        finally:
            dashboard.app.config['PUBLIC_BASE_URL']=saved_base
        self.assertEqual(response.status_code,502)
        self.assertIn('renew WHATSAPP_ACCESS_TOKEN',response.get_json()['error'])
        self.assertEqual(fake_reminders.row['deliveryStatus'],'not_sent')

    def test_missing_whatsapp_phone_is_reported_without_api_request(self):
        assignment,member,fake_assignments,fake_members,fake_reminders=whatsapp_test_records(self.ids['junaid'])
        member['phone']=''
        client=dashboard.app.test_client()
        with client.session_transaction() as session:
            session.update(authenticated=True,csrf_token='whatsapp-no-phone')
        with patch.object(dashboard,'mongo_ready',return_value=True), \
             patch.object(dashboard,'assignments',fake_assignments), \
             patch.object(dashboard,'members',fake_members), \
             patch.object(dashboard,'reminders',fake_reminders), \
             patch('app.requests.post') as post:
            response=client.post(f"/api/assignments/{assignment['_id']}/whatsapp",json={'messageType':'overdue'},headers={'X-CSRF-Token':'whatsapp-no-phone'})
        self.assertEqual(response.status_code,400)
        self.assertIn('Add this member',response.get_json()['error'])
        post.assert_not_called()

    def test_reminders_are_grouped_by_assignment_date_and_send_state(self):
        today = datetime.now(dashboard.REPORTING_TIMEZONE).date()
        yesterday = today - timedelta(days=1)
        older = yesterday - timedelta(days=1)
        yesterday_id, older_id, late_id = ObjectId(), ObjectId(), ObjectId()
        member_ids = [ObjectId(), ObjectId(), ObjectId()]
        rows = [
            {'_id': yesterday_id, 'memberId': member_ids[0], 'date': dashboard.parse_day(yesterday.isoformat()), 'juz': 2, 'status': 'overdue'},
            {'_id': older_id, 'memberId': member_ids[1], 'date': dashboard.parse_day(older.isoformat()), 'juz': 3, 'status': 'overdue'},
            {'_id': late_id, 'memberId': member_ids[2], 'date': dashboard.parse_day(older.isoformat()), 'juz': 4, 'status': 'completed_late'},
        ]
        reminder_rows = [
            {'_id': ObjectId(), 'assignmentId': yesterday_id, 'completionToken': 'y-token', 'status': 'prepared', 'preparedAt': datetime.now(timezone.utc), 'preparationStatus': 'prepared', 'deliveryStatus': 'not_sent'},
            {'_id': ObjectId(), 'assignmentId': older_id, 'completionToken': 'o-token', 'status': 'copied', 'preparedAt': datetime.now(timezone.utc), 'preparationStatus': 'prepared', 'deliveryStatus': 'not_sent'},
        ]
        class Cursor(list):
            def sort(self, key, direction=1):
                return Cursor(sorted(self, key=lambda x: x.get(key), reverse=direction < 0))
        class FakeAssignments:
            def find(self, query):
                return Cursor([r.copy() for r in rows if all(r.get(k) == v for k, v in query.items() if k != 'date') and
                    (('date' not in query) or query['date'].get('$lt', r['date']) > r['date'] or r['date'] == query['date'].get('$lt'))])
        class FakeReminders:
            def find(self, query): return Cursor(reminder_rows)
        class FakeMembers:
            def find_one(self, query):
                idx = member_ids.index(query['_id'])
                return {'_id': query['_id'], 'name': ['Yesterday Reader', 'Older Reader', 'Late Reader'][idx]}
        client = dashboard.app.test_client()
        with client.session_transaction() as session:
            session['authenticated'] = True
        with patch.object(dashboard, 'mongo_ready', return_value=True), patch.object(dashboard, 'assignments', FakeAssignments()), patch.object(dashboard, 'reminders', FakeReminders()), patch.object(dashboard, 'members', FakeMembers()):
            response = client.get('/api/reminders')
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual([x['assignmentDate'] for x in data['yesterday']], [yesterday.isoformat()])
        self.assertEqual([x['assignmentDate'] for x in data['older']], [older.isoformat()])
        self.assertEqual([x['assignmentDate'] for x in data['completedLate']], [older.isoformat()])
        self.assertEqual(data['yesterday'][0]['deliveryStatus'], 'not_sent')

    def test_reminder_send_tracking_is_separate_and_idempotent(self):
        assignment_id, reminder_id = ObjectId(), ObjectId()
        assignment = {'_id': assignment_id, 'memberId': self.ids['junaid'], 'date': dashboard.parse_day('2026-11-27'), 'juz': 11, 'status': 'overdue'}
        reminder = {'_id': reminder_id, 'assignmentId': assignment_id, 'status': 'copied',
            'preparationStatus': 'prepared', 'deliveryStatus': 'not_sent', 'sentAt': None}
        class FakeAssignments:
            def find_one(self, query): return assignment if query.get('_id') == assignment_id and query.get('status') == 'overdue' else None
        class FakeReminders:
            def find_one(self, query): return reminder if query.get('_id') == reminder_id else None
            def update_one(self, query, update):
                if query.get('_id') == reminder_id and reminder['deliveryStatus'] != 'sent':
                    reminder.update(update['$set']); return SimpleNamespace(matched_count=1)
                return SimpleNamespace(matched_count=0)
        client = dashboard.app.test_client()
        with client.session_transaction() as session:
            session.update(authenticated=True, csrf_token='send-csrf')
        with patch.object(dashboard, 'mongo_ready', return_value=True), patch.object(dashboard, 'assignments', FakeAssignments()), patch.object(dashboard, 'reminders', FakeReminders()):
            first = client.post(f'/api/reminders/{reminder_id}/action', json={'action':'mark_sent'}, headers={'X-CSRF-Token':'send-csrf'})
            sent_at = reminder['sentAt']
            second = client.post(f'/api/reminders/{reminder_id}/action', json={'action':'mark_sent'}, headers={'X-CSRF-Token':'send-csrf'})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.get_json()['deliveryStatus'], 'sent')
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.get_json()['alreadySent'])
        self.assertEqual(reminder['preparationStatus'], 'prepared')
        self.assertEqual(reminder['status'], 'copied')
        self.assertEqual(reminder['sentAt'], sent_at)
        self.assertEqual(assignment['status'], 'overdue')

    def test_archive_older_reminders_preserves_assignments_and_excludes_yesterday(self):
        today= datetime.now(dashboard.REPORTING_TIMEZONE).date()
        yesterday=today-timedelta(days=1); old_day=yesterday-timedelta(days=1)
        old_a,old_b,yday,late=ObjectId(),ObjectId(),ObjectId(),ObjectId()
        assignments=[
            {'_id':old_a,'memberId':self.ids['junaid'],'date':dashboard.parse_day(old_day.isoformat()),'juz':2,'status':'overdue','completedAt':None},
            {'_id':old_b,'memberId':self.ids['kotaiba'],'date':dashboard.parse_day(old_day.isoformat()),'juz':3,'status':'overdue','completedAt':None},
            {'_id':yday,'memberId':self.ids['nasserbilal'],'date':dashboard.parse_day(yesterday.isoformat()),'juz':4,'status':'overdue','completedAt':None},
            {'_id':late,'memberId':self.ids['khalidahmad'],'date':dashboard.parse_day(old_day.isoformat()),'juz':5,'status':'completed_late','completedAt':datetime.now(timezone.utc)},
        ]
        reminder_docs={old_a:{'_id':ObjectId(),'assignmentId':old_a,'status':'copied','preparationStatus':'prepared','deliveryStatus':'untracked'}}
        class Cursor(list):
            def sort(self,key,direction=1): return Cursor(sorted(self,key=lambda row:row.get(key),reverse=direction<0))
        class FakeAssignments:
            def find(self,query):
                rows=[r for r in assignments if r['status']==query['status']]
                if 'date' in query: rows=[r for r in rows if r['date']<query['date']['$lt']]
                return Cursor(rows)
        class FakeReminders:
            def find_one(self,query): return reminder_docs.get(query.get('assignmentId'))
            def find(self,query): return list(reminder_docs.values())
            def update_one(self,query,update):
                row=next((r for r in reminder_docs.values() if r['_id']==query['_id']),None)
                if row and row.get('queueStatus')!='archived': row.update(update['$set']); return SimpleNamespace(modified_count=1,matched_count=1)
                return SimpleNamespace(modified_count=0,matched_count=0)
            def insert_one(self,doc):
                reminder_docs[doc['assignmentId']]={**doc,'_id':ObjectId()}
                return SimpleNamespace(inserted_id=reminder_docs[doc['assignmentId']]['_id'])
        class FakeMembers:
            def find_one(self,query): return {'_id':query['_id'],'name':'Test reader'}
        client=dashboard.app.test_client()
        with client.session_transaction() as session: session.update(authenticated=True,username='Basem',csrf_token='archive-csrf')
        with patch.object(dashboard,'mongo_ready',return_value=True),patch.object(dashboard,'assignments',FakeAssignments()),patch.object(dashboard,'reminders',FakeReminders()),patch.object(dashboard,'members',FakeMembers()):
            first=client.post('/api/reminders/older/archive',json={},headers={'X-CSRF-Token':'archive-csrf'})
            second=client.post('/api/reminders/older/archive',json={},headers={'X-CSRF-Token':'archive-csrf'})
            refreshed=client.get('/api/reminders')
        self.assertEqual(first.status_code,200); self.assertEqual(first.get_json()['cleared'],2)
        self.assertEqual(second.status_code,200); self.assertEqual(second.get_json()['cleared'],0)
        self.assertEqual(refreshed.status_code,200)
        self.assertEqual(refreshed.get_json()['older'],[])
        self.assertEqual(len(refreshed.get_json()['yesterday']),1)
        self.assertEqual(len(refreshed.get_json()['completedLate']),1)
        self.assertEqual(reminder_docs[old_a]['queueStatus'],'archived')
        self.assertEqual(reminder_docs[old_b]['queueStatus'],'archived')
        self.assertEqual(reminder_docs[old_a]['status'],'copied')
        self.assertEqual(reminder_docs[old_a]['deliveryStatus'],'untracked')
        self.assertNotIn('completionToken',reminder_docs[old_b])
        self.assertNotIn('queueStatus',reminder_docs.get(yday,{}))
        self.assertEqual([r['status'] for r in assignments],['overdue','overdue','overdue','completed_late'])
        self.assertIsNotNone(assignments[-1]['completedAt'])


    def test_personal_link_route_updates_only_linked_assignment(self):
        from itsdangerous import URLSafeSerializer
        other_id = ObjectId()
        assignment = {
            '_id': ObjectId(), 'memberId': self.ids['junaid'], 'completionLinkNonce': 'route-nonce',
            'date': datetime(2026, 11, 29, tzinfo=timezone.utc), 'juz': 7,
            'startSurah': 7, 'startAyah': 88, 'endSurah': 8, 'endAyah': 40, 'status': 'pending'
        }
        shared_assignment = {'_id':ObjectId(),'memberId':self.ids['kotaiba'],'completionLinkNonce':'shared-nonce',
            'date':datetime(2026,11,29,tzinfo=timezone.utc),'juz':7,'status':'pending'}
        other_assignment = {'_id': other_id, 'memberId': self.ids['kotaiba'], 'completionLinkNonce': 'other-nonce',
            'date': datetime(2026, 11, 29, tzinfo=timezone.utc), 'juz': 8, 'status': 'pending'}
        writes = []
        member_names={self.ids['junaid']:'Junaid',self.ids['kotaiba']:'Kotaiba'}
        class FakeAssignments:
            def find(self, query):
                return [a for a in (assignment, shared_assignment, other_assignment)
                        if all(a.get(k) == v for k, v in query.items())]
            def find_one(self, query):
                row = next((a for a in (assignment, shared_assignment, other_assignment) if query.get('_id') == a['_id']), None)
                if row is None: return None
                for key, value in query.items():
                    if key == '_id': continue
                    if key == 'status' and isinstance(value, dict) and '$in' in value:
                        if row.get(key) not in value['$in']: return None
                    elif row.get(key) != value: return None
                return row
            def update_many(self, query, update):
                ids=query.get('_id',{}).get('$in',[])
                matched=[a for a in (assignment,shared_assignment,other_assignment) if a['_id'] in ids]
                for row in matched: row.update(update['$set']); writes.append(row['_id'])
                return SimpleNamespace(matched_count=len(matched))
        class FakeMembers:
            def find_one(self, query):
                return {'_id':query['_id'],'name':member_names[query['_id']]} if query.get('_id') in member_names else None
        self_id = self.ids['junaid']
        serializer = URLSafeSerializer(dashboard.app.config['SECRET_KEY'], salt='quran-dashboard-personal-completion-v1')
        token = serializer.dumps({'assignmentId': str(assignment['_id']), 'memberId': str(self_id), 'nonce': 'route-nonce'})
        original_completion_change=dashboard.completion_change_for_assignment
        def late_change(status, item, now=None, reported_via='admin'):
            deadline=dashboard.assignment_deadline(item)+timedelta(seconds=1)
            return original_completion_change(status,item,now=deadline,reported_via=reported_via)
        client = dashboard.app.test_client()
        with patch.object(dashboard, 'mongo_ready', return_value=True), patch.object(dashboard, 'assignments', FakeAssignments()), patch.object(dashboard, 'members', FakeMembers()), patch.object(dashboard, 'completion_change_for_assignment',side_effect=late_change):
            page = client.get(f'/complete/{token}')
            self.assertEqual(page.status_code, 200)
            with client.session_transaction() as session:
                csrf = session['csrf_token']
            saved = client.post(f'/complete/{token}', data={'csrf_token': csrf, 'status': 'completed'})
            self.assertEqual(saved.status_code, 200)
            self.assertIn(b'Your completion was saved successfully', saved.data)
            self.assertEqual(assignment['status'], 'completed_late')
            self.assertEqual(shared_assignment['status'], 'completed_late')
            self.assertEqual(assignment['reportedVia'], 'personal_link')
            self.assertEqual(shared_assignment['reportedVia'], 'personal_link')
            self.assertIsNotNone(assignment['completedAt'])
            original_completed_at = assignment['completedAt']
            duplicate = client.post(f'/complete/{token}', data={'csrf_token': csrf, 'status': 'completed'})
            self.assertEqual(duplicate.status_code, 200)
            self.assertIn(b'already marked complete', duplicate.data)
            self.assertEqual(assignment['completedAt'], original_completed_at)
            self.assertEqual(other_assignment['status'], 'pending')
            self.assertEqual(writes, [assignment['_id'],shared_assignment['_id']])
            invalid = client.post(f'/complete/{token}', data={'csrf_token': csrf, 'status': 'pending'})
            self.assertEqual(invalid.status_code, 400)
            self.assertEqual(assignment['status'], 'completed_late')
            bad = serializer.dumps({'assignmentId': str(assignment['_id']), 'memberId': str(self.ids['kotaiba']), 'nonce': 'route-nonce'})
            self.assertEqual(client.get(f'/complete/{bad}').status_code, 404)

    def test_either_shared_member_can_complete_the_shared_juz(self):
        from itsdangerous import URLSafeSerializer
        member_ids=[self.ids['dr-shamel-abd-allah'],self.ids['mohammed-abdul-moiz']]
        names={member_ids[0]:'Dr. Shamel Abd-Allah',member_ids[1]:'Mohammed Abdul Moiz'}
        serializer=URLSafeSerializer(dashboard.app.config['SECRET_KEY'],salt='quran-dashboard-personal-completion-v1')
        for completing_member in member_ids:
            rows=[{'_id':ObjectId(),'memberId':member_id,'completionLinkNonce':f'nonce-{index}',
                   'date':dashboard.parse_day('2099-01-01'),'juz':18,'status':'pending',
                   'startSurah':23,'startAyah':1,'endSurah':25,'endAyah':20}
                  for index,member_id in enumerate(member_ids)]
            linked=next(row for row in rows if row['memberId']==completing_member)
            class FakeAssignments:
                def find(self,query): return [row for row in rows if all(row.get(k)==v for k,v in query.items())]
                def find_one(self,query):
                    row=next((row for row in rows if row['_id']==query.get('_id')),None)
                    if not row: return None
                    for key,value in query.items():
                        if key=='_id': continue
                        if key=='status' and isinstance(value,dict) and '$in' in value:
                            if row.get(key) not in value['$in']: return None
                        elif row.get(key)!=value: return None
                    return row
                def update_many(self,query,update):
                    ids=query['_id']['$in']; matches=[row for row in rows if row['_id'] in ids]
                    for row in matches: row.update(update['$set'])
                    return SimpleNamespace(matched_count=len(matches))
            class FakeMembers:
                def find_one(self,query):
                    return {'_id':query['_id'],'name':names[query['_id']]} if query.get('_id') in names else None
            token=serializer.dumps({'assignmentId':str(linked['_id']),'memberId':str(completing_member),'nonce':linked['completionLinkNonce']})
            client=dashboard.app.test_client()
            with patch.object(dashboard,'mongo_ready',return_value=True),patch.object(dashboard,'assignments',FakeAssignments()),patch.object(dashboard,'members',FakeMembers()),patch.object(dashboard,'reminders',None):
                page=client.get(f'/complete/{token}')
                with client.session_transaction() as session: csrf=session['csrf_token']
                saved=client.post(f'/complete/{token}',data={'csrf_token':csrf,'status':'completed'})
            self.assertEqual(page.status_code,200)
            self.assertEqual(saved.status_code,200)
            self.assertTrue(all(row['status']=='completed' for row in rows))
            self.assertEqual(rows[0]['completedAt'],rows[1]['completedAt'])



    def test_excel_formatter_reports_null_surah_without_crashing(self):
        record = {
            'memberName': 'Dr. Shamel Abd-Allah', 'juz': 14, 'sourceRow': '15A',
            'startSurah': None, 'startAyah': None, 'endSurah': None, 'endAyah': None,
            'templateMissingReason': 'Juz 14 needs 2 separate reading portions, but the Nov. 18 source has 1.'
        }
        with self.assertRaisesRegex(dashboard.IncompleteReadingRangeError, 'Dr. Shamel Abd-Allah.*startSurah'):
            dashboard.format_excel_endpoint(record, 'start')
        message = dashboard.format_excel_reading(record)
        self.assertIn('Reading range not recorded', message)
        self.assertIn('Juz 14', message)

    def test_excel_package_is_valid_zip_with_excel_worksheet(self):
        xlsx = dashboard.build_xlsx_package([6, 48, 97, 22], [(1, 23.25, '')], [], 1)
        with ZipFile(xlsx) as workbook:
            self.assertIsNone(workbook.testzip())
            xml = workbook.read('xl/worksheets/sheet1.xml')
            ElementTree.fromstring(xml)
            self.assertIn(b'sheetData', xml)

    def test_authenticated_admin_routes_require_login(self):
        client = dashboard.app.test_client()
        response = client.get('/api/dashboard?date=2026-11-18')
        self.assertEqual(response.status_code, 401)
        with client.session_transaction() as session: session['csrf_token']='csrf-test'
        send_response=client.post(f'/api/assignments/{ObjectId()}/whatsapp',json={},headers={'X-CSRF-Token':'csrf-test'})
        self.assertEqual(send_response.status_code,401)


def find_member(plan, member_id):
    return next(item for item in plan if item['memberId'] == member_id)


def whatsapp_test_records(member_id):
    assignment={'_id':ObjectId(),'memberId':member_id,'date':dashboard.parse_day('2026-11-29'),
        'juz':18,'status':'overdue','completionLinkNonce':'whatsapp-test-nonce'}
    member={'_id':member_id,'name':'Junaid','phone':'+14155550123','active':True}
    class FakeAssignments:
        def find_one(self,query):
            return assignment if all(assignment.get(key)==value for key,value in query.items()) else None
        def update_one(self,query,update):
            if query.get('_id')==assignment['_id']:
                assignment.update(update.get('$set',{}))
                return SimpleNamespace(matched_count=1,modified_count=1)
            return SimpleNamespace(matched_count=0,modified_count=0)
    class FakeMembers:
        def find_one(self,query):
            return member if query.get('_id')==member['_id'] else None
    class FakeReminders:
        row=None
        def find_one(self,query):
            return self.row if self.row and query.get('assignmentId')==assignment['_id'] else None
        def update_one(self,query,update,upsert=False):
            if '$setOnInsert' in update:
                if self.row is None and upsert:
                    self.row={**update['$setOnInsert'],'_id':ObjectId()}
                    return SimpleNamespace(matched_count=0,upserted_id=self.row['_id'])
                return SimpleNamespace(matched_count=1,upserted_id=None)
            if not self.row or query.get('_id')!=self.row['_id']:
                return SimpleNamespace(matched_count=0,modified_count=0)
            for key,value in query.items():
                if key=='_id': continue
                if isinstance(value,dict) and '$ne' in value:
                    if self.row.get(key)==value['$ne']:
                        return SimpleNamespace(matched_count=0,modified_count=0)
                elif self.row.get(key)!=value:
                    return SimpleNamespace(matched_count=0,modified_count=0)
            self.row.update(update.get('$set',{}))
            return SimpleNamespace(matched_count=1,modified_count=1)
    return assignment,member,FakeAssignments(),FakeMembers(),FakeReminders()


if __name__ == '__main__':
    unittest.main()
