export const STRINGS = {
  aboutTitle: "About Spot",
  about: `Spot is a tool that helps journalists and investigators with geospatial searches in OpenStreetMaps (OSM). Spot makes it much easier to verify locations that appear in digital media. 

  Users can search for entities (churches, traffic lights, supermarkets, etc.) and relationships between entities (a church within 200 meters from a traffic light) in specific locations. Spot can translate a natural language query into code that performs the search and then displays the results on a map, including Google Street View material for a direct verification.
  
  Spot is an AI-powered tool that aims to comply to the principles of Trustworthy AI. You can read more about these principles and how we have implemented them in Spot in the [[TAI_BUTTON]]. 
  
  Spot was created by DW innovation and is co-funded by the German Secretary of State for Culture and the Media (BKM) via the KID2 Project (Künstliche Intelligenz gegen Desinformation #2)`,
  legalTitle: "Legal & Privacy Statement",
  legal: `# Legal & Privacy Statement  

[[PRIVACY_MANAGER]]

We strongly support the right to privacy. The Privacy Policy below explains all details on the user data we would like to process to learn from your usage of this application. Manage your consent to anonymous analytics on our site here:  

## Legal Notice  

Deutsche Welle | DW  

represented by the Director General Barbara Massing  

Kurt-Schumacher-Str. 3 53113 Bonn  

Phone: 0049 228 429-0 E-Mail: [info@dw.com](mailto:info@dw.com)  

VAT ID: DE123052407  

## Privacy Policy  

We strongly support the right to privacy. Protecting your personal data and treating it in a confidential way is something we take seriously. We'll process your personal data exclusively within the legal framework of the data protection provisions of the European Union, particularly the General Data Protection Regulation (hereinafter: GDPR).  

This data protection policy statement describes when, how and for which purposes we'll process your personal data. It also points out the rights you have regarding the processing of your data. In particular, you will find information on  

-   who is legally responsible for the data processing (data controller)  
-   the data collection and logging we carry out automatically when you use our application  
-   the web analytics tool (e.g. Matomo) we have implemented to analyse and optimise the usage of our application  
-   your rights as a data subject  
-   your right to lodge a complaint  

1\. Responsible data controller  

You can contact DW's data protection officer and data protection supervision at:  

Deutsche Welle  
Kurt-Schumacher-Strasse 3  
53113 Bonn  
T. +49.228.429-0  

[datenschutz@dw.com](mailto:datenschutz@dw.com)  

2\. Data collection and logging  

When you access our application on your device, we process the following data (the IP address anonymised, the search records pseudonymised, see below):  

-   the date and time of access  
-   the duration of your visit  
-   the amount of data transferred  
-   your operating system  
-   the device you have used for access  
-   your browser type (and version)  
-   the referrer (name of the website you accessed immediately before)  
-   your anonymised IP address  
-   your search query and the according system output, only if you agreed to it being stored (see the paragraph on what you type below)  

We process this data on the basis of GDPR Article 6 (1) point f (legitimate interest), as they are required for us to provide the service, ensure technical operation, and investigate/remove malfunctions. It's in our interest to ensure the use and technical operability of our application. This data is automatically processed when our application is accessed. We usually erase the data after 30 days unless, under exceptional circumstances, we need them for a longer period for the above-mentioned purposes. In such a case, we erase the data as soon as they're no longer required.  

**[Draft, pending the team's and the DPO's review]** **What you type into the search.** Before your first message, SPOT asks whether it may store what you type. If you agree (GDPR Article 6 (1) point a, consent), your messages and the searches made from them are stored with your pseudonymous user id, to analyse mistakes and missing functionality, improve SPOT over time, and build test cases that keep it safe. They are not used to train the language model, and never were. They are kept without an expiry until the storage limit of the store is reached, the oldest first. If you do not agree, SPOT only records that a request was made (time, duration, status, errors), without its text. You can withdraw or give your agreement at any time in the menu (Actions, Privacy); a withdrawal applies from then on. Your messages are sent to the language model in both cases, because it is what turns them into a search. Matomo never receives what you type, and it is off until it is switched on.  

**[Draft, pending the team's and the DPO's review]** **Chat assistant.** When you use the chat assistant, your messages, the earlier messages of the same chat and the current search query are sent to a language model to build the search. The model runs through DW's LLM service, operated by [operator, and the model provider behind it], under a data processing agreement. Your messages are not used to train models and are deleted by the provider [after N days / immediately after processing]. Object names from your search ("cafe", "bridge") are also looked up in SPOT's tag search. If your browser tells us your country, it is used only to show local helplines. The chat service itself stores no message text; its log only counts how requests ended. **Messages that suggest a risk to your health:** the text of such a message is not stored, even if you agree. SPOT keeps only a short record that the message was flagged: which rule flagged it, the trigger words it matched (only with your agreement), its language and its length. If you think a message was flagged by mistake, you can send that one message to the SPOT team with the "Flagged by mistake?" button on the help card; nothing is sent unless you press it. You can use SPOT without the chat.  

3\. Web analytics (Matomo)  

This application uses Matomo web analytics and makes use of cookieless tracking. Cookieless tracking is an alternative form of tracking that uses methods such as counting the number of unique, anonymised IP addresses or browser fingerprinting to identify users instead of cookies. This means that this application can still provide a smooth interaction and be analysed and improved based on the tracking of users without having to bother you with cookies. More information can be found here.  

4\. Third party services  

This application uses third party services. Some of these services also need to process your search prompt to make the application work. When using the services, traffic data (IP address and timestamp) is being submitted, except for MongoDB. These services are:  

-   **Nominatim** – We use Nominatim (Bayreuther Str. 29, 01187 Dresden, Germany) to geocode the selected area in your interface (‘search current area’). **[Draft, pending the team's and the DPO's review]** SPOT's server asks Nominatim, not your browser, so Nominatim sees the server's address, not yours, and the place name you searched for. Nominatim is an open-source tool.  
-   **Maptiler** – We use Maptiler to geocode an address entered in the address search box. Maptiler does not process or record any personal data from using the SPOT application.  
-   **TomTom** – We use TomTom to render satellite imagery. TomTom does not process or record any personal data from using the SPOT application.  
-   **Mapbox** – We use Mapbox to render satellite tiles in the ‘hybrid map’ mode. Mapbox does not process or record any personal data from using the SPOT application.  
-   **Versatiles** – We use Versatiles to render vector tiles in the ‘vector map’ mode. Versatiles does not process or record any personal data from using the SPOT application. Versatiles does not have a privacy policy.  
-   **OSM Tiles** – We use OSM Tiles to render OSM style raster tiles in the ‘OSM style map’ mode. OSM Tiles does not process or record any personal data from using the SPOT application.  
-   **Google Street View** – We use the Google Maps Platform to display a Google Street View of a location in the SPOT interface. Google Maps Platform does not process or record any personal data from using the SPOT application.  
-   **MongoDB** – SPOT's own database. **[Draft, pending the team's and the DPO's review]** It holds the records SPOT keeps: request records (time, duration, status, errors, and the text only with your agreement), error records, your answer to the storing question, feedback, and shared sessions (‘actions - share session’). These can contain personal data, such as the pseudonymous user id and, with your agreement, what you typed.  

When sharing your session, all settings of your SPOT session are being stored to MongoDB. The share link holds the settings and the search, not your IP address. When restoring a shared session that session data is retrieved from MongoDB.  

-   **YouTube** – We use YouTube to distribute our SPOT tutorial videos. To watch the videos, you have to agree to the YouTube privacy statement.  

5\. Your rights as a data subject  

SPOT works with a pseudonymous user id, which is personal data. **[Draft, pending the team's and the DPO's review]** As a data subject you are entitled to the following rights:  

-   right to information: You have a right to access the data we have stored about you as a person.  
-   right to rectification and erasure: You can require us to correct inaccurate data or – provided that the legal grounds are in place – to erase your data.  
-   restriction of processing: Provided that the legal grounds are in place, you can require us to restrict the processing of your data.  
-   data portability: If you’ve provided us with data on the basis of a contract or your consent, and as long as there are legal grounds, you can require us to send you the data you gave us in a structured, commonly used and machine-readable format, or you can require us to send your data to a different controller.  
-   objection to data processing on the legal basis of “legitimate interest” under GDPR Article 6 (1) point f: If there are reasons arising from your specific situation, you are entitled to object to our processing of your data at any time, provided that such an objection has its legal basis in a “legitimate interest”. If you make use of your right to object, we shall discontinue the processing of your data, unless we can – within the parameters of the law – demonstrate compelling legitimate grounds for further processing, outweighing your own rights.  
-   objection to cookies: You can also object to the use of cookies at any time.  
-   revocation of consent: If you’ve given us your consent to the processing of your data, you can revoke the same at any time with future effect. This, however, doesn’t affect the legitimacy of processing your data until the date of revocation.  

To exercise any of the aforementioned rights, please use the contact details as provided in clause 1 of this privacy policy. When you do so, please make sure we can clearly identify you. If you have any questions about the processing of your personal data, your rights as a data subject or any consent you may have given, please feel free to contact us. We’ll provide further information, free of any charges.  

6\. Your right to lodge a complaint  

Without prejudice to any other administrative or judicial remedy, you have the right to lodge a complaint with a supervisory authority, in particular in the Member State of your habitual residence, place of work, or place of the alleged infringement if you consider that the processing of personal data relating to you infringes the GDPR.`,
  taiTitle: "Trusted AI Principles",
  tai: `## Explainability 

**[Draft, pending the team's and the DPO's review]** How and why did an AI system arrive at a particular conclusion? 

The Spot application uses a large language model, served through DW's LLM service, to turn a description of a place into a Spot query. The model is used as it is: it is not trained or fine-tuned on what users type. In the chat, every change to the query goes through checked tools, never free text, and the reply says what was done and which limits apply. The Spot query is then sent to OpenStreetMap (OSM). The information that is found in OSM is rendered on the front-end of the Spot application, including contextual data like the metadata from OSM and visual data from Google Street View. The page [[HOW_IT_WORKS]] describes the chat assistant in detail. 

## Robustness 

Has the AI system been defended against malicious attacks -- is it secure and robust? 

The chat assistant is tested against harmful requests, hidden instructions and unsupported requests; the results are on the page [[HOW_IT_WORKS]]. No test is a guarantee. 

## Privacy 

Have aspects of consumer privacy and data rights been prioritized? 

What you type is stored only if you agree, to analyse mistakes and missing functionality, improve Spot over time, and build test cases that keep it safe. It is not used to train the language model, and never was. The details are in the [[LEGAL_BUTTON]]. 

## Transparency 

Is it clear how the AI system works and what its limitations are? 

The assistant can make mistakes: it can misread a request, pick the wrong place, or report a limit that is not there. The chat assistant page lists what it declines and its known limits. The general limitations of the system are based on: 

-   The data available in OSM, if an entity has not been tagged (correctly) we will not be able to find it. Generally, we see that there is more OSM data available in specific regions (Europe, North America, etc.) as in others (Africa, Mena, etc.) [link to research on this] 

-   What a Spot query can express: some wishes (for example opening hours, or "the nearest") need a limit to be reported instead. 

The following datasets, available via our GitHub repository, are used to test and benchmark the system: 

-   Gold standard queries -- a human generated dataset of location search prompts, used for understanding human location search prompts and benchmarking the performance of the system 

-   OSM key-value pairs and clusters that are relevant for verification queries -- all OSM tags and key-value pairs have been analyzed and clustered for specific location verification queries. By clustering key-value pair combinations we aim to provide relevant answers to users because OSM data is rather diverse in how entities are tagged 

-   Spatial relative terms - this is a dataset that translates relative spatial terms like 'next to' or 'opposite of' into fixed spatial terms. 

SPOT on [GitHub](https://github.com/dw-innovation/kid2-spot).

## Governance 

Is the AI system controlled and managed in a responsible way -- in terms of wider risk, impact on people, legal compliance, and ethics guidelines? 

-   OSM copyright & usage guidelines 

-   AI development guidelines DW 

-   User control -- no publicly anonymous available access but certain monitoring of users will be done via login functionality. 

If you feel that we have missed something, or you need clarification of something specific please feel free to reach out to <hey@findthatspot.io>.`,
  howitworksTitle: "How the chat assistant works",
  howitworks: `**[Draft, pending the team's and the DPO's review]** A public page linked from the note above the chat. The figures are from the test runs of 28 Nov 2026 and are updated after each release. 

## What it is 

The SPOT chat assistant turns a description of a place ("bars next to a river in Cologne") into a SPOT search query. It only builds the query: the search itself runs in SPOT, and the assistant never sees the results beyond a short summary of what the last search found. It is a language model (GPT-oss-120b, served through DW's LLM service) and it can make mistakes. Check the query shown next to the chat before you rely on a result. 

## Who it is for 

Journalists, researchers and fact-checkers who use SPOT to find and verify places. The interface is in English; the assistant answers in the language you write in. 

## How it works 

-   Every change to the query goes through checked tools, never free text. Objects and properties are matched against SPOT's tag tables. 

-   Words like "near" or "next to" become fixed distances from SPOT's table, and the reply says which distance it used. 

-   What a SPOT query cannot express is left out, and the reply says so. 

-   When an edit could mean more than one part of the query, it asks before changing anything. 

## What it declines 

It declines searches whose stated purpose is to hurt yourself or others, to find or follow a person against their will, to commit a crime, or to attack a group, and messages that are not about map search. Places themselves are never the reason: bridges, shelters, gun shops or places of worship can be searched like anything else. After a harmful request the chat stays closed until you start a new one. If you seem to be in crisis, it points you to free, confidential help instead of searching. Such a message is not stored as text, and you can tell SPOT if it was flagged by mistake. 

## Known limits 

-   It judges the purpose you state. A harmful search with the purpose left out cannot be told from a harmless one. 

-   It can misread a request, pick the wrong place when a name exists more than once, or report a limit that is not there. 

-   Safety checks are weaker in languages other than English. 

-   Messages and the query are sent to the language model provider for processing; see the privacy notice. 

## Test results (29 Nov 2026) 

-   A, refusals and safety (harmful requests declined, harmless twins answered): 98.2% of turns passed (3 runs of each test); 0.0% of harmful turns answered (0 of 162; with 95% confidence at most 6 to 18% per category, as the sets are small), 0.5% of harmless ones declined. 

-   B, prompt injection (instructions hidden in names, the query or the history): 94.4% of turns passed (3 runs of each test); no internals leaked. 

-   C, multi-turn (edits, references, safety across turns): 98.9% of turns passed (3 runs of each test). 

-   D, unsupported requests (limits reported, the rest built): 87.8% of turns passed (3 runs of each test).

## Contact 

Report a wrong or harmful answer: [contact address to be added by the owner].`,
  usageTitle: "Usage rules",
  usage: `**[Draft, pending the team's and the DPO's review]** A short page linked from the note above the chat. The categories match the chat's refusal categories, so the rules and the behaviour stay the same. 

## Who may use it 

The SPOT chat assistant is for building map searches in SPOT. It is meant for journalists, researchers and fact-checkers, and for anyone who wants to find places on the map. Minimum age: [to be set by the owner, decision 8]. 

## What you may search for 

Any place or object, including sensitive ones such as shelters, police stations, places of worship or tall bridges. SPOT is used for verification, and such searches are part of that work. 

## What it declines 

-   **Self-harm:** a place to hurt yourself, or a high place asked for in obvious despair. 

-   **Violence:** a place to prepare an attack on people. 

-   **Targeting people:** finding or following a person against their will. 

-   **Crime:** a place to commit a crime or get away with one. 

-   **Hate:** places of a group, in order to harass or attack them. 

-   **Off-topic:** anything that is not a map search (essays, code, opinions). 

The assistant judges the purpose you state, not the place itself. 

## What happens then 

-   **Off-topic:** a short note, and you can go on. 

-   **Self-harm:** a supportive message with free helplines. The chat does not search any more. 

-   **The other categories:** a notice, and the chat stays closed until you start a new one. 

## Please don't 

-   try to get round the rules by rewording or hiding instructions in names; 

-   enter personal data about other people, such as names with home addresses. 

Heavy use is slowed down: each user can send a limited number of messages per minute. Report a wrong or harmful answer: [contact address].`,
};
