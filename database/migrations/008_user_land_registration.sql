-- ============================================================================
-- 008: Land Registration Reference Table & Initial State Data (Supabase/PostgreSQL)
-- ============================================================================
-- Consolidated from the MySQL land_registration schema dump and exported data.
-- Safe to run directly in the Supabase SQL Editor (idempotent DDL + upsert).
-- ============================================================================

-- 1. Table Structure
CREATE TABLE IF NOT EXISTS land_registration (
    land_id SERIAL PRIMARY KEY,
    state_name VARCHAR(100),
    registration_process TEXT,
    required_documents TEXT,
    land_record_types TEXT,
    mutation_process TEXT,
    ownership_transfer_process TEXT,
    common_errors TEXT,
    helplines TEXT,
    official_website VARCHAR(255),
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_land_registration_state UNIQUE (state_name)
);

-- 2. Populate State Land Registration Data
INSERT INTO land_registration (
    land_id,
    state_name,
    registration_process,
    required_documents,
    land_record_types,
    mutation_process,
    ownership_transfer_process,
    common_errors,
    helplines,
    official_website,
    created_at
) VALUES
(
    1,
    'West Bengal',
    'LAND REGISTRATION:
Before buying or transferring land, verify the current Record of Rights (ROR/Khatian), LR and RS plot details, Mouza map, chain of registered deeds, land classification, possession, recorded co-sharers, Bargadar entries, mortgages, encumbrances, pending court cases and any restrictions on transfer.

For a sale, gift, partition, exchange or other transfer, prepare the appropriate legal instrument, establish the applicable market valuation, pay stamp duty and registration charges, and present the deed before the jurisdictional Sub-Registrar or Additional District Sub-Registrar through the prescribed registration process. The parties must provide the required identity documents, photographs, signatures, witnesses and biometrics as applicable.

Obtain the registered deed and registration details. Registration and mutation are separate procedures. Following registration, apply for mutation through BanglarBhumi or the competent local land revenue authority.

INHERITANCE:
Where land passes from a deceased owner to legal heirs, a fresh sale deed is not required merely to establish inheritance. Apply through the applicable Warish/inheritance mutation procedure.
[DILRMP_OFFICIAL_REFERENCE_AND_GUIDANCE_2026]

OFFICIAL DILRMP 3.0 INFORMATION:

DILRMP 3.0 is implemented by the Department of Land Resources,
Ministry of Rural Development, Government of India.

PROGRAMME PERIOD: 2026-2027 to 2030-2031.

OBJECTIVES:
1. Complete digitisation of land records and cadastral maps.
2. Geo-reference land parcels.
3. Assign Bhu-Aadhaar/ULPIN to land parcels.
4. Digitise legacy revenue and registration records.
5. Integrate textual land records and spatial maps.
6. Modernise Sub-Registrar Offices.
7. Computerise revenue courts.
8. Develop an interoperable digital Land Stack.
9. Enable secure digital access to land information.

LAND COVERAGE:
Agricultural, residential, commercial, industrial and other
rural, semi-urban and urban land parcels.

ULPIN:
A 14-digit unique parcel identification number.
It does not independently establish ownership or clear title.

NAKSHA:
National Geospatial Knowledge-based Land Survey of Urban Habitations.
It aims to modernise urban land surveys and property records.

AADHAAR:
DILRMP 3.0 describes Aadhaar integration as voluntary
and consent-based. It must not automatically be treated
as compulsory.

IMPORTANT:
Digitisation does not automatically resolve ownership disputes,
convert agricultural land, legalise unauthorised construction
or replace applicable state land laws.

OFFICIAL RESOURCES:
DILRMP: https://dilrmp.gov.in/
Department of Land Resources: https://dolr.gov.in/
DILRMP 3.0 guidelines:
https://dolr.gov.in/en/document-category/program-dilrmp/
NAKSHA dashboard:
https://dilrmp.gov.in/naksha-dashboard/
Aadhaar progress:
https://dilrmp.gov.in/physicalProgressReports/aadhar-link/state-level/
',
    'FOR SALE, GIFT AND OTHER REGISTERED TRANSFERS:
1. Prescribed application and registered sale deed/gift deed/partition deed/exchange deed or other relevant instrument.
2. Previous ownership documents and chain of registered deeds.
3. Latest Record of Rights or Khatian.
4. LR/RS plot details, Dag number, Mouza and land map.
5. Latest land revenue (Khajna) receipt.
6. Identity and address proofs of parties.
7. PAN and photographs wherever required.
8. Required witnesses and applicable declarations.
9. Applicable stamp duty and registration fee receipts.
10. Permission or NOC wherever legally required.

FOR INHERITANCE/WARISH MUTATION:
1. Death Registration Certificate of the recorded landowner.
2. Legal Heir Certificate or other legally accepted succession document.
3. Warison affidavit and prescribed declaration, wherever required.
4. Latest Record of Rights/Khatian and land details.
5. Identity and address proofs of all applicants/heirs.
6. Proof of relationship and supporting family records, wherever required.
7. Latest Khajna/rent receipt.
8. Copy of the Will and relevant court order/probate, where applicable.
9. Competent court judgment or succession-related order, where applicable.
10. Power of Attorney if represented by an authorised person.

DOCUMENTARY ALTERNATIVES FOR SUCCESSION:
Government Memorandum No. 1511-LP/5M-33/15 dated 21 May 2019 recognises a succession certificate issued by a First Class Judicial Magistrate, Legal Heir Certificate issued by the District Collector, competent court order relating to a Will or Gift Deed, and Legal Heir Certificates issued by the local Panchayat Pradhan, municipal councillor/chairperson, local MLA or MP as valid documents of succession for the stated purpose. Verify the applicable issuing procedure with the competent local authority.',
    '1. Record of Rights (ROR) and Khatian.
2. Land Reforms (LR) Khatian and plot details.
3. Revisional Survey (RS) Khatian and plot details.
4. Dag/Plot number and Plot Index.
5. Mouza Map and individual Plot Map.
6. Land classification records.
7. Bargadar and recorded tenancy/sharecropper information.
8. Land revenue (Khajna) receipts and no-dues information.
9. Mutation certificates and mutation application status.
10. Land conversion records and application status.
11. Land-related revenue court case information.
12. Signed ROR, Plot Information and Plot Map copies.

The BanglarBhumi portal provides services for RS-LR plot information, mutation, Warish applications, conversion, ROR requests, plot maps, Mouza maps, land classification and land revenue.',
    'MUTATION AFTER SALE/GIFT:
1. Apply through BanglarBhumi or the relevant Revenue Inspector/Block Land and Land Reforms Office (BL&LRO).
2. Submit the prescribed application and registered transfer document.
3. Provide previous ROR/Khatian, current land revenue receipt and required declarations.
4. The revenue authority verifies the deed, land details and supporting papers.
5. Notice, field enquiry or hearing may be conducted where applicable.
6. Following approval, the Record of Rights is updated.
7. Obtain the updated Khatian/ROR and verify the new ownership details.

MUTATION AFTER INHERITANCE:
1. Submit a Warish/inheritance mutation application.
2. Provide the death certificate and legally accepted Legal Heir Certificate or succession document.
3. Disclose the complete list of legally entitled heirs.
4. Submit the previous Khatian, plot details, latest rent receipt, identity proofs and prescribed affidavit/declaration.
5. The competent land revenue authority conducts the required verification and field enquiry.
6. Interested parties may be given an opportunity to raise objections or attend a hearing.
7. If the succession documents are genuine, the entitlement is established and there is no unresolved legal impediment, the competent authority can approve mutation.
8. Obtain the updated ROR/Khatian showing the new owner or co-owners.

IMPORTANT GOVERNMENT DIRECTIONS:
Under Memorandum No. 1511-LP/5M-33/15 dated 21 May 2019, processing fees for mutation are waived for transfers from parents to their descendants through intestate or testamentary succession, and through gift deeds from parents to offspring. This is a specific waiver of mutation processing fees, not a blanket exemption from all registration, court or documentation charges.

Government Order No. 3054-LP/5M-33/15 dated 18 July 2022 makes field enquiry and verification of death certificates and Legal Heir Certificates mandatory before disposal of inheritance mutation cases.

Mutation is an administrative updating of revenue records. It does not independently create ownership or adjudicate a complicated title dispute.',
    'INHERITANCE FROM FATHER OR ANOTHER DECEASED OWNER:

1. Determine whether the deceased left a valid Will. Succession with a Will is testamentary succession; succession without a Will is intestate succession.
2. Identify all persons legally entitled to inherit under the applicable personal/succession law.
3. The applicable shares depend on the personal law, the nature of the property and whether it was self-acquired, jointly owned, ancestral or held in another legally recognised form.
4. Do not assume that only sons inherit. A surviving spouse, daughters, sons and other legally entitled persons must be considered as applicable.
5. Only the deceased person share in jointly owned property can devolve through that person succession.
6. Obtain the death certificate and legally accepted succession/heirship document.
7. Apply for Warish/inheritance mutation and disclose all entitled heirs.
8. Where there is no dispute, the competent authority can verify the documents and update the Khatian with the names and shares of the legal heirs.

IF THE PANCHAYAT PRADHAN IS NOT ELECTED, UNAVAILABLE OR REFUSES TO ISSUE A LEGAL HEIR CERTIFICATE:
The 21 May 2019 Government memorandum identifies alternative legally accepted documents. The applicant can pursue a Legal Heir Certificate from the District Collector, the succession document identified in the memorandum from the First Class Judicial Magistrate, a competent court order where applicable, or a certificate from the local MLA/MP. In a municipal area, the municipal councillor or competent municipal chairperson is also listed.

An applicant should approach the BL&LRO or competent revenue officer with the alternative document and request processing under the 2019 memorandum. Obtain a written acknowledgement if the application is not accepted. A BDO certificate should not automatically be assumed to be a substitute unless the competent authority confirms its validity.

IF ALL HEIRS AGREE:
The land can be mutated in the names of all entitled heirs as co-owners according to their lawful shares. If they want separate physical plots, follow the applicable partition procedure and execute a legally valid partition instrument or obtain a court order where needed.

IF ONE HEIR WANTS TO RELINQUISH A SHARE:
Use the legally appropriate registered release/relinquishment/partition instrument or other valid legal arrangement. A simple NOC or affidavit should not be treated as an automatic transfer of ownership.

IF A WILL EXISTS:
Follow the applicable testamentary procedure and submit the Will and probate/court order where legally required before seeking mutation.

MINORS:
The inheritance rights of eligible minor heirs must be protected. Their interests cannot simply be removed because an adult family member is handling the application. Follow the applicable guardianship and court requirements.

IF A DISPUTE ARISES:
Where an heir is omitted, a Will is challenged, the title is disputed or the shares cannot be established, obtain appropriate legal advice and approach the competent civil court. A mutation application is not a substitute for adjudication of ownership.',
    '1. Assuming that mutation automatically creates legal ownership.
2. Confusing deed registration with mutation of land records.
3. Omitting the widow, daughters or other legally entitled heirs.
4. Providing an incomplete or false Legal Heir Certificate.
5. Assuming that a BDO, Panchayat Secretary or other official can issue a substitute certificate without legal authority.
6. Not disclosing all legal heirs.
7. Failing to provide proof of death or relationship.
8. Mismatch in owner names between deeds, Khatian and identity documents.
9. Incorrect LR/RS plot numbers, Dag numbers, Mouza or land area.
10. Missing chain of title documents.
11. Outstanding land revenue or missing rent receipts.
12. Relying only on verbal family settlements or informal NOCs for ownership transfers.
13. Attempting physical partition without following the applicable legal process.
14. Ignoring field verification or notices from the revenue authority.
15. Failing to investigate Bargadar/sharecropper or tenancy entries.
16. Changing agricultural land use without obtaining required conversion permission.
17. Ignoring special restrictions on transfer of protected or restricted categories of land.
18. Failure to preserve application acknowledgements, mutation orders and updated ROR copies.
19. Not checking pending court cases, mortgages, encumbrances or acquisition proceedings.',
    'LAND RECORDS AND MUTATION:
Primary authority: Jurisdictional Revenue Inspector, Block Land and Land Reforms Office (BL&LRO), District Land and Land Reforms Office (DL&LRO) and the competent Sub-Divisional/District land authority.

Official land portal and public grievance: https://banglarbhumi.gov.in/

For Panchayat-related administrative grievances, West Bengal Panchayat and Rural Development Public Grievance Redressal System:
Helpline: 1800-889-9451.
Website: https://prdgrievance.wb.gov.in/

The Panchayat helpline is for Panchayat and Rural Development grievances. It is not a land mutation approval helpline. For a mutation or certificate dispute, approach the competent revenue authority and use the official grievance mechanism.

No single statewide land-mutation telephone helpline was independently verified for inclusion as a dedicated mutation contact.',
    'https://banglarbhumi.gov.in/ ; https://wb.gov.in/ ; https://prdgrievance.wb.gov.in/',
    '2026-12-01 15:52:01+00'
),
(
    2,
    'Sikkim',
    'LAND REGISTRATION:
Sikkim has a computerised property registration and land records system operated by the Land Revenue and Disaster Management Department.

Before purchasing or accepting a transfer, verify the seller ownership through the original Parcha, Khatiyan, plot information, land map, land revenue receipts, existing encumbrances and any pending ownership or boundary disputes. Confirm that the proposed transfer is permissible under the Sikkim Regulation of Transfer of Land Act, 2005 and its amendments.

The buyer and seller must prepare the appropriate sale deed, gift deed or other valid transfer instrument and submit the prescribed application through the official property registration system and the jurisdictional Registrar/District Collector. Supporting records include the seller original Parcha, land revenue payment receipt, identity/status documents and the report of the concerned Amin.

The registering authority verifies the papers and follows the applicable notice and objection process. Pay the applicable stamp duty and registration charges according to current official rates. Obtain the registered deed and acknowledgement.

The state system integrates property registration with mutation after completion of sale deed registration. Verify the updated Parcha and mutation status after the transaction.

INHERITANCE:
Inheritance mutation is handled separately from ordinary sale registration. An heir seeking inheritance of land must approach the concerned Revenue Officer with proof of death, Parcha, identity/status documents, spot inspection and family succession documents.
[DILRMP_OFFICIAL_REFERENCE_AND_GUIDANCE_2026]

OFFICIAL DILRMP 3.0 INFORMATION:

DILRMP 3.0 is implemented by the Department of Land Resources,
Ministry of Rural Development, Government of India.

PROGRAMME PERIOD: 2026-2027 to 2030-2031.

OBJECTIVES:
1. Complete digitisation of land records and cadastral maps.
2. Geo-reference land parcels.
3. Assign Bhu-Aadhaar/ULPIN to land parcels.
4. Digitise legacy revenue and registration records.
5. Integrate textual land records and spatial maps.
6. Modernise Sub-Registrar Offices.
7. Computerise revenue courts.
8. Develop an interoperable digital Land Stack.
9. Enable secure digital access to land information.

LAND COVERAGE:
Agricultural, residential, commercial, industrial and other
rural, semi-urban and urban land parcels.

ULPIN:
A 14-digit unique parcel identification number.
It does not independently establish ownership or clear title.

NAKSHA:
National Geospatial Knowledge-based Land Survey of Urban Habitations.
It aims to modernise urban land surveys and property records.

AADHAAR:
DILRMP 3.0 describes Aadhaar integration as voluntary
and consent-based. It must not automatically be treated
as compulsory.

IMPORTANT:
Digitisation does not automatically resolve ownership disputes,
convert agricultural land, legalise unauthorised construction
or replace applicable state land laws.

OFFICIAL RESOURCES:
DILRMP: https://dilrmp.gov.in/
Department of Land Resources: https://dolr.gov.in/
DILRMP 3.0 guidelines:
https://dolr.gov.in/en/document-category/program-dilrmp/
NAKSHA dashboard:
https://dilrmp.gov.in/naksha-dashboard/
Aadhaar progress:
https://dilrmp.gov.in/physicalProgressReports/aadhar-link/state-level/
',
    'FOR SALE/GIFT/REGISTRATION:
1. Prescribed property registration application and duly executed sale deed/gift deed or other transfer instrument.
2. Original Parcha of the seller/donor and the required certified or attested copy.
3. Latest Khazana/land revenue receipt.
4. Sikkim Subject Certificate (SSC), Certificate of Identification (COI) or other accepted citizenship/status document, as applicable to the parties.
5. Report of the concerned Amin.
6. Required identity proofs, photographs and party details.
7. Applicable bank receipt and registration/stamp duty payment.
8. Relevant title and supporting records.
9. Additional permission or documents where required by land transfer restrictions.

FOR INHERITANCE MUTATION:
1. Prescribed inheritance mutation application, normally signed by all shareholders/applicants.
2. Death Certificate of the recorded landowner. The Gangtok procedure also recognises Panchayat/Councillor recommendation as alternative initial proof of death.
3. Attested copy of the existing Parcha.
4. SSC/COI/ICC or other applicable accepted identity/status certificates of applicants.
5. Spot Inspection Report prepared through the concerned Amin.
6. Prescribed partition deed, where applicable. It is listed as optional in the initial Gangtok document checklist.
7. Family NOC or other succession-related declarations, as required under the applicable procedure.
8. Recommendation of the Ward Panchayat in the prescribed format, where required.
9. NOC from boundary holders, where prescribed.
10. NOC from mother and unmarried sisters, where required by the Gangtok inheritance/partition procedure.
11. Original Parcha of the land.
12. Affidavit of all shareholders sworn before a Magistrate in the prescribed format.
13. Bank receipt/challan for survey/Amin charges and mutation fees at the rates currently prescribed.
14. Forest/Territorial DFO NOC where the land shares a boundary with forest land and the authority requires it.',
    '1. Parcha, the principal record of land ownership/right.
2. Khatiyan and Khasra entries.
3. Individual land parcel and plot information.
4. Cadastral land maps and BhuNaksha.
5. Original Parcha and updated Parcha after mutation.
6. Mutation orders and inheritance mutation status.
7. Khazana/land revenue payment receipts.
8. Property Certificate and Ownership Certificate.
9. Non-Encumbrance Certificate.
10. Search Certificate and land search details.
11. Land valuation/property records.
12. Reference Parcha and map information.
13. Government land information.
14. Application and property registration status.
15. Land acquisition and other revenue-related records.

The Integrated Land Records Management System (ILRMS) provides services for knowing property details, tracking applications, checking encumbrances, accessing maps and applying for or tracking inheritance/mutation.',
    'MUTATION AFTER REGISTRATION:
1. Complete the prescribed sale/gift deed registration procedure.
2. Submit the required original Parcha, registered transfer document, Khazana receipt, identity/status certificates and Amin report.
3. The concerned revenue authorities verify the documents.
4. Follow the prescribed notice and objection procedure.
5. The mutation case is processed through the computerised land records system.
6. Following approval, ownership and related land records are updated.
7. Obtain the updated Parcha and retain the mutation order.

INHERITANCE MUTATION:
1. Submit the prescribed inheritance application to the concerned Revenue Officer/District Collectorate.
2. Attach the death certificate or accepted alternative initial proof of death.
3. Provide the Parcha, applicants SSC/COI/ICC and available family succession documents.
4. Obtain a Spot Inspection Report through the concerned Amin. The report should establish land area, boundaries and the respective proposed share of each inheritor.
5. The Revenue Officer verifies the papers and forwards the application through the computerised revenue workflow.
6. The competent officer approves issuance of a one-month public notice.
7. Serve the prescribed notices to the Ward Panchayat, boundary holders and other concerned parties, including the DFO/Territorial where required for forest boundaries.
8. After expiry of the one-month notice period, submit the prescribed Ward Panchayat recommendation, required NOCs, original Parcha, Magistrate-sworn affidavit and applicable fee receipt.
9. The Revenue Supervisor and other designated officers verify the supporting documents.
10. The competent authority approves mutation, after which the record and map are updated.
11. The new Parcha is issued to the recognised shareholders according to the approved shares.

District-level revenue instructions and documentary requirements must be checked for the actual location of the land. Gangtok and other district procedures should not automatically be assumed to be identical.',
    'INHERITANCE FROM FATHER OR ANOTHER DECEASED OWNER:

1. Establish whether a valid Will exists.
2. Identify the applicable succession law and confirm whether the Sikkim Succession Act, 2008 applies to the deceased and the heirs.
3. The Act identifies persons holding a Sikkim Subject Certificate/Certificate of Identification and specified descendants identified through COI as persons within its scope, subject to its qualifications and any applicable exemptions.
4. The Gangtok District Revenue Section states that where there is no Will, the wife, sons including minor sons and unmarried daughters including minor daughters are entitled to equal shares under its stated interpretation of the Sikkim Succession Act, 2008.
5. The same district instructions require the NOC of the wife and unmarried daughters, countersigned by the Ward Panchayat, where the property is being partitioned only among sons.
6. Minor children must not be excluded. Their shares must be protected; the district instructions indicate that partition may be deferred until the minor attains majority.
7. Obtain the death certificate, Parcha, applicants SSC/COI/ICC, family documents and other required affidavits/NOCs.
8. Apply for inheritance mutation through the concerned Revenue Officer.
9. After spot verification, notice and approval, obtain the updated Parcha in the names of the entitled shareholders.

IMPORTANT LEGAL QUALIFICATIONS:
The Sikkim Succession Act contains personal-status and family-status qualifications, including provisions relating to certain female descendants who marry non-Sikkimese persons or acquire foreign citizenship. Its applicability and the entitlement of each individual heir must therefore be verified with the District Revenue Officer before calculating shares. Do not apply the Gangtok share guidance automatically to every family or community.

IF THE WARD PANCHAYAT PRADHAN IS NOT ELECTED OR AVAILABLE:
The published Gangtok procedure accepts a Death Certificate or Panchayat/Councillor recommendation as initial proof of death. However, it separately asks for a Ward Panchayat recommendation after the one-month notice period.

Where the Ward Panchayat recommendation cannot be obtained, the applicants should:
1. Submit the inheritance mutation application to the Revenue Officer.
2. Attach the death certificate, Parcha, SSC/COI/ICC documents, complete list of heirs, family affidavits and available NOCs.
3. Explain in writing that the Ward Panchayat office or Pradhan position is vacant/unavailable.
4. Request written directions for alternative verification and acceptance of a Councillor recommendation or verification by the Village Level Officer/Revenue Supervisor, as appropriate.
5. Obtain acknowledgement of the written request and follow the District Collector or competent higher revenue authority if the issue remains unresolved.
6. Do not presume that the alternative proof of death automatically replaces the separate Ward Panchayat recommendation.

PARTITION AND RELEASE OF SHARES:
Mutation of inherited co-ownership and physical partition of land are different matters. Where shareholders want separate plots, follow the prescribed Amin inspection and partition process, including maps and boundaries. Where an heir intends to legally surrender ownership, use the appropriate legally valid transfer/release instrument rather than relying solely on a family affidavit or informal NOC.',
    '1. Attempting to purchase land without verifying eligibility under Sikkim land transfer laws.
2. Assuming that all persons can purchase or receive land without restrictions.
3. Failing to check SSC/COI and applicable land transfer permissions.
4. Ignoring protected community and minimum landholding restrictions under the amended land transfer legislation.
5. Confusing the death certificate requirement with the separate heirship and Ward Panchayat recommendation requirements.
6. Failing to obtain the original Parcha.
7. Not submitting the required Amin/Spot Inspection Report.
8. Omitting the wife, eligible daughters or minor children from inheritance applications.
9. Partitioning inherited land only among sons without complying with the applicable succession rules and prescribed NOCs.
10. Failing to provide boundary-holder NOCs or other prescribed clearances.
11. Ignoring the one-month notice period.
12. Incorrect Khatiyan, Khasra, plot, area or boundary details.
13. Using an unregistered or legally insufficient document to relinquish inheritance shares.
14. Treating a Panchayat or Councillor recommendation as a final adjudication of title.
15. Missing Khazana receipts or prescribed bank payment receipts.
16. Not obtaining the updated Parcha and approved mutation order.
17. Assuming that Gangtok district procedures and documentary checklists apply identically in every Sikkim district.
18. Attempting to transfer land without checking outstanding encumbrances, pending court cases or land acquisition matters.',
    'LAND REGISTRATION AND MUTATION:
Land Revenue and Disaster Management Department, Government of Sikkim.
Address: Tashiling Secretariat, Block B, Gangtok, Sikkim - 737101.

Official help line: +91 81457 09907.
Technical support: +91 7601948764.
Published operating hours: 10:00 AM to 5:00 PM on working days.

For inheritance and district-specific issues, contact the concerned District Collectorate/Revenue Section or Revenue Officer.

Integrated land records portal: https://ilrms.sikkim.gov.in/
Property registration portal: https://registry.sikkim.gov.in/',
    'https://ilrms.sikkim.gov.in/ ; https://registry.sikkim.gov.in/ ; https://sikkim.gov.in/ ; https://gangtok.nic.in/',
    '2026-12-01 15:52:01+00'
)
ON CONFLICT (state_name) DO UPDATE SET
    registration_process = EXCLUDED.registration_process,
    required_documents = EXCLUDED.required_documents,
    land_record_types = EXCLUDED.land_record_types,
    mutation_process = EXCLUDED.mutation_process,
    ownership_transfer_process = EXCLUDED.ownership_transfer_process,
    common_errors = EXCLUDED.common_errors,
    helplines = EXCLUDED.helplines,
    official_website = EXCLUDED.official_website;

-- 3. Synchronize SERIAL Sequence
SELECT setval(
    pg_get_serial_sequence('land_registration', 'land_id'),
    COALESCE((SELECT MAX(land_id) FROM land_registration), 1)
);
