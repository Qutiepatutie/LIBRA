import styles from "../../../styles/library/showBook/bookinfos.module.css"
import { useState } from "react";

import { useUser } from "../../../contexts/useUsers";

export default function BookInfos({ bookDetails, details, handleChange, isEdit }){
    const [showTags, setShowTags] = useState(false);
    
    const { user } = useUser();
    const role = user.role;

    const tags = bookDetails.tags || [];
    const visibleTags = showTags ? tags : tags.slice(0, 6);
    
    return (
        <div className={styles.infos}>
            <div className={styles.header}>
                <div className={styles.title}>
                    <p>{bookDetails.title}</p>
                    <p>By <span>{bookDetails.author}</span></p>
                </div>
                <div className={styles.tagsContainer}>
                    <p className={styles.label}>Tags</p>
                    <div className={styles.tagList}>
                        {visibleTags.map(tag => (
                            <span key={tag} className={styles.tag}>
                                {tag}
                            </span>
                        ))}
                    </div>

                    {tags.length > 6 && (
                        <button
                            type="button"
                            className={styles.seeMore}
                            onClick={() => setShowTags(prev => !prev)}
                        >
                            {showTags ? "See Less ↑" : "See More ↓"}
                        </button>
                        
                    )}
                </div>
            </div>
            <div className={styles.description}>
                {role === "admin" ? (
                    <textarea
                        name="description"
                        value={bookDetails.description}
                        onChange={handleChange}
                        readOnly={!isEdit}
                        className={isEdit ? styles.edit : styles.noEdit}
                        // style={{outline: "none"}}
                    />
                ) : (
                    <div className={styles.noEdit}>
                        <p>{bookDetails.description}</p> 
                    </div>
                )}
            </div>
            <div className={styles.details}>
                {Object.keys(details).map((key, index) => {
                    if(key === "description" || key === "tags") return;

                    return (
                        <p key={index} className={styles[key.replaceAll(" ","-").toLowerCase()]}>
                            <span className={styles.label}>{details[key]}:</span>
                            
                            {role === "admin" ? (
                                <input
                                    type="text"
                                    name={key}
                                    className={styles.edit}
                                    readOnly={!isEdit || key === "isbn"}
                                    value={bookDetails[key]}
                                    onChange={handleChange}
                                />
                            ) : (
                                <span className={styles.noEdit}>
                                    {bookDetails[key] || "-"}
                                </span>
                            )}
                        </p>
                    )
                })}
            </div>
        </div>
    );
}
