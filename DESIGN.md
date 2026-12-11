Task: Add a footer to all the webpages

docker-container:
# checkout the source code
    - checkout source code (git clone <repository_url>)
# run the copilot command to perform the task
    - copilot -p "task: Add a footer to all the webpages"
# publish the changes
    - git status
    - git add .
    - git commit -m "Add footer to all the webpages"
    - git push -u origin feat/task-<id>
# create a pull request
    - gh pr create --title "Add footer to all the webpages" --body "This PR adds a footer to all the webpages." --base main --head feat/task-<id>


1. Worker lifecycle + database tracking
2. Automatic test execution
3. AI self-correction loop
4. Secure GitHub webhook
5. AI QA/Code Reviewer


I wanted to create Login and signpu pages for the current nextgen collab project. 
Requirements: 
 - Login page, signup page. 
 - role based access control(Users,Owners)
 - Login page should contain(Email,Password).
 - Signup page should contain(Required things like username, user emailid, password, re-enter password, role(User,Owner)).
 - Follow Authentication,Validation rules for both the pages.



